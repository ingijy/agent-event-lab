"""Revisions of permission are not necessarily revisions of an obligation."""
from dataclasses import replace
import unittest

from eventlab import replay
from eventlab.hub import Feed
from eventlab.session import Session
from test_access_receipts import Timeline
from test_assignments import item, run


def push(notes):
    return [(n.at, n.reference, n.previous) for n in notes if n.kind == "push"]


class AuthorityRevisions(unittest.TestCase):
    def test_silent_while_work_is_current_then_correct_the_written_receipt(self):
        for bulk in (False, True):
            for mode in ("focus", "rule_first"):
                for returned in ("neither", "read", "push", "both"):
                    with self.subTest(refresh=bulk, mode=mode, access=returned):
                        end = item(3, read=returned in ("read", "both"), push=returned in ("push", "both"))
                        notes, app = run((0, item()), (140, item(2, read=False, push=False)), (320, end),
                                         (510, item(4, assignee="peer")), (720, "/查"), bulk=bulk, mode=mode)
                        self.assertEqual(push(notes), [(50, "R1", None), (560, "R1", None)])
                        self.assertNotIn(item().text, app.events[1]["value"])
                        self.assertNotIn(item().text, [n.text for n in notes if n.at > 120])
                        self.assertFalse(any(n.kind == "push" and "一号" in n.text for n in notes if n.at > 120))
                        self.assertIn([app.events[0]["key"], 11, "invalidate", True], app._mail_checks)

    def test_show_must_recheck_access_but_uses_the_actual_receipt(self):
        notes, _ = run((0, item()), (110, item(2, read=False, push=False)),
                       (250, "查来信 检票钳"), (350, item(3, push=False)),
                       (480, "查来信 检票钳"), (650, item(4, state="done")), (810, "/查"))
        answers = [n for n in notes if n.kind == "answer"]
        self.assertNotIn("一号", answers[0].text)
        self.assertIn("一号", answers[1].text)
        self.assertEqual(answers[1].reference, "R1")
        self.assertEqual(push(notes), [(50, "R1", None), (700, "R1", None)])

    def test_never_inherit_a_number_before_its_first_write(self):
        for early in (False, True):
            first = item(1, push=early)
            notes, _ = run((0, first), (10, item(2, read=False, push=False)),
                           (90, item(3)), (300, item(4, state="done")), (490, "/查"))
            visible = push(notes)
            self.assertEqual(len(visible), 2)
            self.assertGreaterEqual(visible[0][0], 90)
            self.assertIsNotNone(visible[0][1])
            self.assertEqual(visible[0][1], visible[1][1])

    def test_lost_right_to_correct_cannot_be_recovered_by_reading(self):
        notes, _ = run((0, item()), (170, item(2, read=False, push=False)),
                       (330, item(3, push=False)),
                       (500, item(4, state="cancelled", invalidate=False)), (680, "/查"))
        self.assertEqual(push(notes), [(50, "R1", None)])

    def test_hidden_new_action_must_not_be_called_a_withdrawal(self):
        for new in (item(2, "务必改交门岗。", read=False, push=False),
                    item(2, expires=900, read=False, push=False),
                    item(2, urgent=True, read=False, push=False),
                    item(4, read=False, push=False)):
            with self.subTest(new=new):
                notes, app = run((0, item()), (170, new), (315, "/查"))
                self.assertEqual(push(notes), [(50, "R1", None), (220, "R1", None)])
                issue = [n for n in notes if n.kind == "push"][-1]
                self.assertNotIn("撤回", issue.text)
                self.assertNotIn("不再直接", issue.text)
                self.assertIn("核实", issue.text)
                self.assertNotIn("门岗", str(app.events) + issue.text)
                self.assertNotIn("一号", issue.text)

    def test_later_change_of_meaning_or_expiry_breaks_continuity(self):
        for later in (item(3, "请把票换到侧台。"), item(3, state="done"),
                      item(3, assignee="peer"), item(3, state="waiting")):
            with self.subTest(change=later):
                notes, _ = run((0, item()), (120, item(2, read=False, push=False)),
                               (250, later), (450, "/查"))
                sent = [n for n in notes if n.kind == "push"]
                self.assertEqual(len(sent), 2)
                self.assertGreaterEqual(sent[1].at, 250)
                self.assertIn("R1", (sent[1].reference, sent[1].previous))
        def tick(box):
            box.tasks("counter").advance()
        notes, _ = run((0, item(expires=300)), (120, item(2, expires=300, read=False, push=False)),
                       (300, tick), (500, "/查"))
        self.assertEqual(push(notes), [(50, "R1", None), (350, "R1", None)])

    def test_blocked_or_unresolved_is_not_a_confirmed_withdrawal(self):
        for row in (item(2, state="waiting"), item(2, state="waiting", read=False),
                    item(2, state="unresolved"), item(2, starts=400), item(2, assignee=None)):
            with self.subTest(row=row):
                notes, _ = run((0, item()), (120, row), (270, "/查"))
                self.assertEqual(push(notes), [(50, "R1", None), (170, "R1", None)])
                issue = [n for n in notes if n.kind == "push"][-1]
                self.assertNotIn("撤回", issue.text)
                self.assertIn("核实", issue.text)

    def test_externally_versioned_prerequisite_is_never_matched_by_redacted_text(self):
        child = dict(version=1, participants=["staff"], text="领取新标签。", requires=[["parent", "b"]])
        parent = dict(version=1, participants=["other"], completed_by=["other"], text="前置私文。")
        allowed = {"push", "read", "invalidate"}
        hub = Timeline("staff", {
            "child": Feed(lambda _: child, lambda p, k, v, purpose: purpose in allowed),
            "parent": Feed(lambda _: parent, lambda p, k, v, purpose: purpose == "status")})

        def restrict():
            allowed.intersection_update({"invalidate"})
            hub.port("child").notify("a")

        def update():
            parent["version"] = 2
            hub.port("parent").notify("b")

        hub.steps = [(0, lambda: hub.port("parent").notify("b")),
                     (5, lambda: hub.port("child").notify("a")), (150, restrict), (360, update)]
        notes = []
        app = Session(hub, window=100, receiver=lambda n: notes.append(n) is None,
                      capture=True, track_mail=True)
        out = app.run(None, max_calls=0)
        self.assertEqual(replay.verify(*replay.snapshot(app)), out)
        self.assertEqual(push(notes), [(55, "R1", None), (410, "R1", None)])
        self.assertNotIn("前置私文", str(notes) + str(app.events))
        self.assertNotIn("撤回", notes[-1].text)
        self.assertNotIn("标签", notes[-1].text)

    def test_real_reassignment_and_reopening_with_identical_words(self):
        former = item(2, assignee="peer")
        notes, _ = run((0, item()), (120, former), (310, item(3, read=False, push=False)),
                       (480, item(4)), (710, "/查"))
        visible = push(notes)
        self.assertEqual(len(visible), 3)
        self.assertEqual(visible[1][1], "R1")
        self.assertNotEqual(visible[2][1], "R1")
        self.assertTrue(any(n.kind == "push" and n.at > 480 and item().text in n.text for n in notes))
