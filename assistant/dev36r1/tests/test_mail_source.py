"""A host observation can block a write. Only explicit new input reconsiders it."""
from copy import deepcopy
import unittest

from eventlab.replay import snapshot, verify
from eventlab.session import MailMessage, Session
from test_mail_changes import A, AGAIN, AWAY, B, DISPUTE, FIND, Steps


class SourceChecks(unittest.TestCase):
    def trial(self, *steps, grant=None, method="rule_first", track=True):
        box = Steps(steps)
        self.calls, self.notes = [], []

        def check(key, seq, purpose):
            self.calls.append((box.clock(), key, seq, purpose))
            return False if grant is None else grant(*self.calls[-1])

        self.app = Session(box, method, track_mail=track, allow_once=True, check_mail=check,
                           window=40, receiver=lambda m: self.notes.append(m) is None, capture=True)
        stats = self.app.run(None, max_calls=0)
        self.assertEqual(stats["visible"], len(self.notes))
        self.pair = snapshot(self.app)
        self.assertEqual(stats, verify(*self.pair))
        self.assertEqual(len(self.calls), len(self.pair[1]["mail_checks"]))
        self.alerts = [n for n in self.notes if n.kind == "push"]
        self.answers = [n for n in self.notes if n.kind == "answer"]

    def test_no_bypass_through_lists_counts_followup_or_numbers(self):
        for method in ("rule_first", "focus"):
            for track in (False, True):
                self.trial((0, A, B), (40, "查看来信", "回查来信", "谁提到了我？"),
                           (80, "上一封来信的原文是什么？", "回查第 2 页"),
                           (120, "查看来信 1", "回查来信 R1", FIND, AGAIN),
                           grant=lambda t,k,s,p: k == "b" and p == "read", method=method, track=track)
                self.assertEqual(9, len(self.answers))
                self.assertFalse(self.alerts)
                self.assertNotRegex(str(self.answers), "白瓷厅|陶艺楼|R[0-9]+|2 封|2 条|第 1/")
                self.assertFalse(any(isinstance(n, MailMessage) for n in self.answers))

    def test_checked_at_every_reuse_no_sticky_authority(self):
        self.trial((0, A, FIND), (50, AGAIN), (100, AGAIN), (200, AWAY),
                   grant=lambda t,k,s,p: t == 0)
        self.assertIn(A[2], self.answers[0].text)
        self.assertNotRegex(str(self.answers[1:]), "白瓷厅|R[0-9]+")
        self.assertFalse(self.alerts)
        self.assertEqual(["read", "read", "invalidate"], [c[3] for c in self.calls])
        self.assertEqual({"read": 1, "push": 0, "invalidate": 1}, self.app.mail_denials)

    def test_explicit_invalidation_uses_current_source_revision(self):
        for change in (AWAY, DISPUTE):
            for permitted in (True, False):
                for question in (True, False):
                    self.trial((0, A, FIND), (30, change, *((AGAIN,) if question else ())),
                               grant=lambda t,k,s,p: p == "read" or permitted)
                    self.assertTrue(all(c[1:] == ("a", change[1], "invalidate") for c in self.calls[1:]))
                    after = self.answers[1:] + self.alerts
                    self.assertNotRegex(str(after), "白瓷厅|落叶厅|黑莓亭")
                    self.assertEqual(int(permitted), sum(isinstance(n, MailMessage) for n in after))
                    self.assertEqual(int(permitted and not question), len(self.alerts))

    def test_identical_pending_text_checked_at_the_latest_revision(self):
        copy = ("a", 2, A[2])
        for allowed in (1, 2):
            self.trial((0, A), (10, copy), grant=lambda t,k,s,p: s == allowed)
            self.assertEqual([(20, "a", 2, "push")], self.calls)
            self.assertEqual(int(allowed == 2), len(self.alerts))

    def test_explicit_redelivery_rechecks_once_after_a_refusal(self):
        copy = ("a", 2, A[2])
        for method in ("rule_first", "focus"):
            for second in (A, copy):
                self.trial((0, A), (100, second, second), (150, second),
                           method=method, grant=lambda t,k,s,p: t > 99)
                self.assertEqual([20, 120], [c[0] for c in self.calls])
                self.assertEqual(1, len(self.alerts))
                self.assertEqual("R" + str(second[1]), self.alerts[0].reference)
                self.assertEqual(1, self.app.mail_denials["push"])

    def test_redelivery_cannot_revive_revoked_or_disclosed_mail(self):
        for when in ((60, AWAY), (60, DISPUTE), (60, "/停", "/开"), (60, FIND)):
            self.trial((0, A), when, (100, A), grant=lambda t,k,s,p: t > 40)
            self.assertFalse(self.alerts)
            self.assertEqual(1, sum(c[-1] == "push" for c in self.calls))
        self.trial((0, A), (100, A), (110, AWAY), grant=lambda t,k,s,p: t > 40)
        self.assertFalse(self.alerts)

    def test_replay_rejects_missing_extra_wrong_and_untyped_observations(self):
        self.trial((0, A), (40, FIND))
        ev, info = self.pair
        first, second = info["mail_checks"]
        self.assertEqual([["a", 1, "push", False], ["a", 1, "read", False]],
                         info["mail_checks"])
        for rows in (None, [], [second], [second, first], [first, second, first],
                     [["b", 1, "push", False], second], [["a", 2, "push", False], second],
                     [["a", True, "push", False], second], [["a", 1, "push", 0], second],
                     [first, ["a", 1, "read", True]]):
            damaged = deepcopy(info)
            damaged["mail_checks"] = rows
            with self.subTest(checks=rows), self.assertRaises(ValueError):
                verify(ev, damaged)

    def test_only_a_synchronous_checker(self):
        async def delayed(*args):
            return True
        for invalid in (True, "yes", False, 1, delayed):
            with self.assertRaises(TypeError):
                Session(Steps([(0, A)]), check_mail=invalid)
