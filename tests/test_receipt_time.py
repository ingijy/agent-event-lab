import unittest

from eventlab.lifecycle import LifecycleLedger


class ReceiptTimeTests(unittest.TestCase):
    def setUp(self):
        self.l = LifecycleLedger()
        self.r = self.l.candidate("task", "first", 5)

    def test_no_future_ready_or_release(self):
        self.l.ready(self.r.id, 12)
        with self.assertRaises(ValueError):
            self.l.deliver(self.r.id, 11)
        self.l.withhold(self.r.id, 13)
        with self.assertRaises(ValueError):
            self.l.release(self.r.id, 12)
        self.l.release(self.r.id, 14)
        with self.assertRaises(ValueError):
            self.l.deliver(self.r.id, 13)
        self.assertEqual(self.l.deliver(self.r.id, 14).kind, "initial")

    def test_no_retroactive_blocking_or_cancellation(self):
        with self.assertRaises(ValueError):
            self.l.withhold(self.r.id, 4)
        self.l.deliver(self.r.id, 7)
        with self.assertRaises(ValueError):
            self.l.withhold(self.r.id, 8)
        with self.assertRaises(ValueError):
            self.l.withdraw(self.r.id, 6)
        self.assertEqual(self.r.status(), "delivered_unread")

    def test_cannot_release_a_superseded_reminder(self):
        self.l.withhold(self.r.id, 6)
        self.l.candidate("task", "another", 7)
        with self.assertRaises(ValueError):
            self.l.release(self.r.id, 8)
        self.assertEqual(self.r.withheld_at, 6)

    def test_candidate_never_inherits_future_feedback_or_cancellation(self):
        self.l.deliver(self.r.id, 7)
        self.l.mark_read(self.r.id, 15)
        with self.assertRaises(ValueError):
            self.l.candidate("task", "newer", 10)
        self.l.withdraw(self.r.id, 16)
        with self.assertRaises(ValueError):
            self.l.reopen("task", "again", 15)
        self.assertIs(self.r, self.l.current("task"))
        self.assertEqual(self.l.reopen("task", "again", 16).ordinal, 2)

    def test_a_late_read_of_an_old_card_does_not_rewrite_history(self):
        self.l.deliver(self.r.id, 6)
        new = self.l.candidate("task", "second", 8)
        # This read is timestamped after delivery of version 2, even if ingested first.
        self.l.mark_read(self.r.id, 14)
        self.assertEqual(self.l.deliver(new.id, 10).kind, "same_item_update")
        self.assertIsNone(self.l.view("task")["read_at"])
        self.assertEqual(self.r.read_at, 14)

    def test_handling_suppresses_unread_queue_without_inventing_a_read(self):
        self.l.deliver(self.r.id, 6)
        self.l.mark_handled(self.r.id, 8)
        view = self.l.view("task")
        self.assertFalse(view["unread_after_delivery"])
        self.assertIsNone(view["read_at"])
        self.assertEqual(view["handled_at"], 8)

    def test_reject_clock_values_which_bypass_ordering(self):
        for t in (True, -1, float("nan"), None):
            with self.subTest(t=t), self.assertRaises(ValueError):
                self.l.candidate("other", "another", t)
            with self.subTest(t=t), self.assertRaises(ValueError):
                self.l.ready(self.r.id, t)
        self.assertIsNone(self.l.current("other"))
        self.assertIsNone(self.r.ready_at)
