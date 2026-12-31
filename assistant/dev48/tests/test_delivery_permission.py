"""A permission change, a mute and a successful receipt are different facts."""
import unittest
from dataclasses import replace

from eventlab import replay
from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.owner import OwnerInput
from eventlab.session import Session


class ClockInbox(AssignmentInbox):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.actions and (deadline is None or self.actions[0][0] <= deadline):
            self.now, callback = self.actions.pop(0)
            callback()
        elif deadline is not None:
            self.now = max(self.now, deadline)
        else:
            self.close()


OFF, ON, ASK = "暂停事项提醒", "恢复全部事项提醒", "查看待办"
READ = Assignment(1, "u", "active", "请核对本班账目。", read=True, urgent=True, invalidate=True)
SEND = replace(READ, revision=2, push=True)


class ReceiptTests(unittest.TestCase):
    def run_steps(self, bulk, *steps):
        rows, notes = {}, []
        box = ClockInbox("u", {"a": rows.get})
        owner, origin = OwnerInput(box), box.tasks("a")
        def admit(i, action):
            if isinstance(action, str):
                owner.work(i, action)
                return
            key, version = action
            rows[key] = version
            if bulk:
                origin.refresh([key])
            else:
                origin.notify(key)
        box.actions = [(t, lambda i=i, a=a: admit(i,a)) for i,(t,a) in enumerate(steps,1)]
        app = Session(box, work="local", track_mail=True, capture=True, window=100,
                      receiver=lambda n: notes.append(n) is None)
        report = app.run(None, max_calls=0)
        self.assertEqual(report, replay.verify(*replay.snapshot(app)))
        self.assertEqual(report["calls"], 0)
        if any(a == ASK for t,a in steps):
            self.assertTrue(any(n.kind=="answer" and READ.text in n.text for n in notes))
        return [(n.reference,n.text,n.at) for n in notes if n.kind=="push"]

    def test_newly_permitted_unseen_item_is_not_old_muted_work(self):
        for bulk in (False, True):
            for first in (0, 180):
                with self.subTest(bulk=bulk, first=first):
                    events = sorted([(first, ("a", READ)), (100, OFF), (300, ON),
                                     (420, ("a", SEND)), (550, ("a", replace(SEND, revision=3)))])
                    pushes = self.run_steps(bulk, *events)
                    self.assertEqual(len(pushes), 1)
                    ref, text, at = pushes[0]
                    self.assertEqual((ref,at), ("R2",470))
                    self.assertIn(READ.text, text)

    def test_successful_lookup_covers_only_that_visible_request(self):
        for bulk in (False, True):
            with self.subTest(bulk=bulk):
                same = self.run_steps(bulk, (0, ("a", READ)), (110, ASK), (220, ("a", SEND)))
                self.assertEqual(same, [])
                other = self.run_steps(bulk, (0, OFF), (120, ("b", READ)), (220, ASK),
                                       (320, ("a", READ)), (420, ON), (520, ("a", SEND)))
                self.assertEqual([r for r,_,_ in other], ["R3"])
                different = replace(SEND, text="请给下班同事交接。")
                update = self.run_steps(bulk, (0, ("a", READ)), (120, ASK),
                                        (210, ("a", different)))
                self.assertEqual(len(update), 1)
                self.assertIn(different.text, update[0][1])

    def test_no_history_replay_or_stale_grant(self):
        for bulk in (False, True):
            for initial, last in ((replace(READ, push=True), SEND), (READ, replace(SEND, push=False))):
                with self.subTest(bulk=bulk, initial=initial):
                    self.assertFalse(self.run_steps(bulk, (0, OFF), (100, ("a", initial)),
                                                    (200, ON), (300, ("a", last))))
            revoked = replace(READ, revision=3)
            self.assertFalse(self.run_steps(bulk, (0, OFF), (120, ("a", READ)),
                                            (220, ON), (320, ("a", SEND)), (330, ("a", revoked))))

    def test_pause_cancels_waiting_work_without_making_the_window_a_policy(self):
        for resume in (55, 220):
            for pause in (5, 45):
                events = sorted([(pause, OFF), (20, ("a", SEND)), (resume, ON),
                                 (resume+1, ("b", SEND))])
                pushes = self.run_steps(False, *events)
                self.assertEqual([ref for ref, _, _ in pushes], ["R2"])

    def test_renew_after_an_earlier_permitted_version_was_quiet(self):
        notes = self.run_steps(False, (0, OFF), (100, ("a", SEND)),
                               (220, ("a", replace(READ, revision=3))), (340, ON),
                               (460, ("a", replace(SEND, revision=4))))
        self.assertEqual([ref for ref,_,_ in notes], ["R3"])

    def test_a_read_does_not_cover_later_escalation(self):
        notes = self.run_steps(False, (0, ("a", replace(READ, urgent=False))),
                               (100, ASK), (220, ("a", SEND)))
        self.assertEqual([ref for ref,_,_ in notes], ["R2"])
