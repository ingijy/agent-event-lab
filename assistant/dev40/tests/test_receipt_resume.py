"""Reconcile an acknowledged instruction without replaying the muted stream."""
from dataclasses import replace
import unittest

from eventlab import replay
from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.owner import OwnerInput
from eventlab.receipts import Receipt, review_change
from eventlab.session import Session


PAUSE, RESUME = "暂停事项提醒", "恢复全部事项提醒"
START = Assignment(1, "u", "active", "请核对旧件", push=True, read=True)
END = Assignment(2, None, "cancelled", "私有背景", invalidate=True)


class Box(AssignmentInbox):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.steps and (deadline is None or self.steps[0][0] <= deadline):
            self.now, op = self.steps.pop(0)
            op()
        elif deadline is not None:
            self.now = max(self.now, deadline)
        else:
            self.close()


class ReceiptTests(unittest.TestCase):
    def test_shadow_requires_actual_and_exact_receipt_and_current_evidence(self):
        old = Receipt("origin:task", 7, 21)
        for value, key, seq, on, ended, grant, expected in [
                (None, old.subject, 8, True, True, True, "unseen"),
                (old, "other:task", 8, True, True, True, "unrelated"),
                (old, old.subject, 7, True, True, True, "unchanged"),
                (old, old.subject, 8, False, True, True, "silent"),
                (old, old.subject, 8, True, False, True, "unconfirmed"),
                (old, old.subject, 8, True, True, None, "check"),
                (old, old.subject, 8, True, True, 1, "blocked"),
                (old, old.subject, 8, True, True, True, "correct")]:
            self.assertEqual(review_change(value, key, seq, enabled=on, retired=ended,
                                           authorized=grant), expected)

    def observe(self, *steps, on_write=None, on_check=None):
        rows, messages = {}, []

        def current(k):
            if on_check:
                on_check(box, owner, rows, k)
            return rows.get(k)

        box = Box("u", {"a": current, "b": lambda k: rows.get("b" + k)})
        owner = OwnerInput(box)

        def act(seq, op):
            if isinstance(op, str):
                if op.startswith("/"):
                    owner.post(seq, op)
                else:
                    owner.work(seq, op)
                return
            key, item = op
            rows[key] = item
            source = "b" if key.startswith("b") else "a"
            box.tasks(source).notify(key[-1])

        def receive(note):
            messages.append(note)
            if on_write:
                on_write(box, owner, rows, note)
            return True

        box.steps = [(at, lambda i=i, op=op: act(i, op)) for i, (at, op) in enumerate(steps, 1)]
        app = Session(box, work="local", track_mail=True, capture=True,
                      window=100, receiver=receive)
        report = app.run(None, max_calls=0)
        self.assertEqual(report["calls"], 0)
        self.assertEqual(report, replay.verify(*replay.snapshot(app)))
        self.assertNotIn("私有背景", str(messages))
        return [(n.reference, n.at) for n in messages if n.kind == "push"]

    def test_pause_during_window_and_after_window_never_loses_acknowledgement(self):
        for delay in (1, 100):
            for command in (RESUME, "只提醒急事", "撤销事项设置"):
                with self.subTest(delay=delay, command=command):
                    seen = self.observe((0, ("k", START)), (200, PAUSE), (220, ("k", END)),
                                        (220 + delay, command), (500, PAUSE), (600, RESUME))
                    self.assertEqual(seen, [("R1", 50), ("R1", 220 + delay)])

    def test_no_invented_or_cross_source_reference(self):
        for limit in (20, 180):
            seen = self.observe((0, ("k", START)), (limit, PAUSE), (210, ("bk", START)),
                                (260, ("bk", END)), (270, ("k", END)), (500, RESUME))
            self.assertEqual(seen, [] if limit < 50 else [("R1", 50), ("R1", 500)])

    def test_only_positive_business_evidence_with_live_grant(self):
        for item, include in [
                (replace(END, invalidate=False), False),
                (replace(END, state="waiting", assignee="u"), False),
                (replace(END, state="unresolved", assignee="u"), False),
                (replace(END, state="active", assignee="u"), False),
                (replace(END, state="active", assignee=None), False),
                (replace(END, state="active", assignee="other"), True),
                (replace(END, state="active", assignee="other", copies=("u",), read=True), True),
                (replace(END, state="done"), True)]:
            with self.subTest(item=item):
                seen = self.observe((0, ("k", START)), (160, PAUSE),
                                    (300, ("k", item)), (700, RESUME))
                self.assertEqual(seen, [("R1", 50)] + ([("R1", 700)] if include else []))

    def test_global_stop_and_new_activity_supersede_dormant_change(self):
        for next_steps in [((400, "/停"), (430, "/开")),
                           ((400, ("k", replace(START, revision=3, invalidate=True))),)]:
            seen = self.observe((0, ("k", START)), (160, PAUSE), (250, ("k", END)),
                                *next_steps, (600, RESUME))
            self.assertEqual(seen, [("R1", 50)])

    def test_no_stale_grant_across_writes(self):
        def revoke(box, owner, rows, note):
            if getattr(note, "mail_status", None) == "unavailable":
                rows["y"] = replace(END, invalidate=False, revision=3)
        seen = self.observe((0, ("x", START)), (170, ("y", START)), (350, PAUSE),
                            (410, ("x", END)), (430, ("y", END)), (700, RESUME), on_write=revoke)
        self.assertEqual(seen, [("R1", 50), ("R2", 220), ("R1", 700)])

    def test_recheck_during_which_a_new_pause_is_admitted(self):
        interrupted = []
        def submit(box, owner, rows, key):
            if box.clock() == 600 and not interrupted:
                interrupted.append(owner.work(20, PAUSE))
        seen = self.observe((0, ("k", START)), (160, PAUSE), (250, ("k", END)),
                            (600, RESUME), on_check=submit)
        self.assertEqual(len(interrupted), 1)
        self.assertEqual(seen, [("R1", 50)])
