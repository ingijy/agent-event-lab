"""Lifecycle counterexamples: old versions, read/handled, withdrawals and distinct items."""
import unittest

from eventlab.domain import Event, State, VERIFY
from eventlab.feeds import board
from eventlab.lifecycle import LifecycleLedger


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.ledger = LifecycleLedger()

    def test_delivery_does_not_imply_read_or_handled(self):
        rev = self.ledger.candidate("paper", "请确认清单", 0)
        self.ledger.deliver(rev.id, 10)
        v = self.ledger.view("paper")
        self.assertEqual(v["status"], "delivered_unread")
        self.assertIsNone(v["read_at"])
        self.assertIsNone(v["handled_at"])
        self.assertTrue(v["unread_after_delivery"])
        self.ledger.mark_read(rev.id, 20)
        self.assertEqual(self.ledger.view("paper")["status"], "read")
        self.ledger.mark_handled(rev.id, 30)
        v = self.ledger.view("paper")
        self.assertEqual((v["status"], v["read_at"], v["handled_at"]), ("handled", 20, 30))

    def test_rapid_updates_supersede_before_delivery_and_block_old_revision(self):
        rev1 = self.ledger.candidate("gate", "集合地点为南门", 0)
        rev2 = self.ledger.candidate("gate", "集合地点为北门", 10)
        self.assertEqual(rev1.status(), "superseded")
        self.assertEqual(rev2.status(), "candidate")
        with self.assertRaises(ValueError):
            self.ledger.deliver(rev1.id, 20)
        self.assertEqual(self.ledger.deliver(rev2.id, 20).kind, "initial")

    def test_read_old_then_new_revision_is_unread_and_marked_new_after_read(self):
        old = self.ledger.candidate("gate", "集合地点为南门", 0)
        self.ledger.deliver(old.id, 10)
        self.ledger.mark_read(old.id, 20)
        new = self.ledger.candidate("gate", "集合地点为北门", 30)
        delivery = self.ledger.deliver(new.id, 40)
        self.assertEqual(delivery.kind, "new_after_read")
        self.assertEqual(old.status(), "superseded")
        self.assertEqual(old.read_at, 20)
        v = self.ledger.view("gate")
        self.assertEqual((v["text"], v["status"]), ("集合地点为北门", "delivered_unread"))
        self.assertIsNone(v["read_at"])

    def test_handled_then_late_message_does_not_reopen_but_a_real_new_version_does(self):
        old = self.ledger.candidate("paper", "@我 请确认清单", 0)
        self.ledger.deliver(old.id, 10)
        self.ledger.mark_handled(old.id, 20)
        self.ledger.receive(Event(30, "inbox", "paper", 1, "@我 请确认清单"),
                            disposition="stale", reason="同源乱序")
        self.assertEqual(self.ledger.view("paper")["status"], "handled")
        self.assertEqual(self.ledger.counts(), {"initial": 1})
        new = self.ledger.candidate("paper", "@我 补交确认清单", 40)
        self.assertEqual(self.ledger.deliver(new.id, 50).kind, "reopened_after_handled")

    def test_same_text_in_two_items_is_never_merged(self):
        a = self.ledger.candidate("first", "@我 请确认演示清单", 0)
        b = self.ledger.candidate("second", "@我 请确认演示清单", 0)
        self.assertEqual(self.ledger.deliver(a.id, 10).kind, "initial")
        self.assertEqual(self.ledger.deliver(b.id, 10).kind, "initial")
        self.assertEqual((len(self.ledger.history("first")), len(self.ledger.history("second"))), (1, 1))
        self.assertEqual(self.ledger.counts(), {"initial": 2})

    def test_cross_source_conflict_is_an_update_of_the_same_gate_item(self):
        state = State()
        ledger = LifecycleLedger()
        card, _ = state.apply(board())
        first = ledger.candidate(card.key, card.text, card.start)
        ledger.deliver(first.id, 10)
        card, _ = state.apply(Event(100, "group", "gate", 1, "北门"))
        self.assertEqual(card.key, "gate")
        self.assertEqual(card.text, VERIFY)
        second = ledger.candidate(card.key, card.text, 100)
        self.assertEqual(ledger.deliver(second.id, 110).kind, "same_item_update")
        self.assertEqual(ledger.counts(), {"initial": 1, "same_item_update": 1})

    def test_temporary_withhold_blocks_delivery_and_can_be_released(self):
        rev = self.ledger.candidate("paper", "@我 请确认清单", 0)
        self.ledger.withhold(rev.id, 10, reason="临时暂停全部提醒")
        self.assertEqual(rev.status(), "withheld")
        with self.assertRaises(ValueError):
            self.ledger.deliver(rev.id, 20)
        self.ledger.release(rev.id, 30)
        self.assertEqual(rev.status(), "candidate")
        self.assertEqual(self.ledger.deliver(rev.id, 40).kind, "initial")

    def test_delivered_then_withdrawn_keeps_history_and_reopen_is_labelled(self):
        rev = self.ledger.candidate("gate", "集合地点为南门", 0)
        self.ledger.deliver(rev.id, 10)
        self.ledger.withdraw(rev.id, 20, reason="用户更正")
        v = self.ledger.view("gate")
        self.assertEqual((v["status"], v["delivered_at"], v["withdrawn_at"]), ("withdrawn", 10, 20))
        self.assertEqual(len(self.ledger.deliveries), 1)
        again = self.ledger.reopen("gate", "集合地点为北门", 30)
        self.assertEqual(self.ledger.deliver(again.id, 40).kind, "reopened_after_withdrawal")

    def test_cancelled_or_expired_new_revision_is_not_deliverable(self):
        rev = self.ledger.candidate("gate", "集合地点为南门", 0)
        self.ledger.expire(rev.id, 10)
        with self.assertRaises(ValueError):
            self.ledger.deliver(rev.id, 20)
        with self.assertRaises(ValueError):
            self.ledger.deliver(self.ledger.candidate("gate", "集合地点为北门", 30).id, 20)

    def test_semantic_pending_receipts_are_retained_and_never_become_candidates_implicitly(self):
        event = Event(5, "group", "m-1", 1, "设备调试同学，十点前复测电压")
        self.ledger.receive(event, disposition="semantic_pending", reason="rule did not select")
        self.assertEqual(len(self.ledger.pending_semantic()), 1)
        self.assertIsNone(self.ledger.view("m-1"))
        self.assertIs(self.ledger.receipts[0].event, event)

    def test_sensor_short_persistent_and_disconnect_reconnect_lifecycle(self):
        # A short excursion is withdrawn before delivery: kept in history, not sent.
        short = self.ledger.candidate("case", "高温", 80)
        self.ledger.withdraw(short.id, 100, reason="reading recovered")
        self.assertEqual(self.ledger.view("case")["status"], "withdrawn")
        self.assertEqual(self.ledger.counts(), {})
        # A persistent anomaly is delivered; a disconnect withdraws it; reconnect reopens.
        persistent = self.ledger.candidate("case", "持续高温", 200, reopened=True)
        self.ledger.deliver(persistent.id, 220)
        self.ledger.mark_read(persistent.id, 230)
        self.ledger.withdraw(persistent.id, 300, reason="sensor disconnected")
        again = self.ledger.candidate("case", "持续高温", 500, reopened=True)
        delivery = self.ledger.deliver(again.id, 520)
        self.assertEqual(delivery.kind, "reopened_after_withdrawal")
        self.assertEqual(self.ledger.view("case")["status"], "delivered_unread")

    def test_a_new_revision_cannot_be_dated_before_the_previous_delivery(self):
        old = self.ledger.candidate("paper", "清单", 0)
        self.ledger.deliver(old.id, 100)
        with self.assertRaises(ValueError):
            self.ledger.candidate("paper", "新清单", 50)


if __name__ == "__main__":
    unittest.main()
