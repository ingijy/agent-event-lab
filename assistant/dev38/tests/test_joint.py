"""The two old suites pass separately. These probes exercise their shared boundaries."""
from importlib import import_module
import unittest

from eventlab.domain import Event

per_item = import_module("experiments.2026-12-25-lifecycle.rule_per_item")
wait_each = import_module("experiments.2026-12-25-lifecycle.wait_each")


class JointTests(unittest.TestCase):
    def test_deadlines_coexist_with_digest_retraction(self):
        rows = [Event(0, "group", "notice", 1, "原文南门"),
                Event(50, "group", "paper", 1, "今日活动"),
                Event(2200, "group", "notice", 2, "@我 改到北门")]
        out = per_item.simulate_rule_per_item(rows, service=350)
        digest, = out["digests"]
        self.assertTrue(digest["substituted"])
        self.assertIn("今日活动", digest["text"])
        self.assertNotIn("南门", digest["text"])
        self.assertEqual(out["notifications"][0]["key"], "group/notice")

    def test_no_multi_card_admission_after_invalidated_head(self):
        engine = wait_each.WaitEachEngine()
        engine.arrive(Event(0, "organizer", "gate", 1, "北门"))
        engine.arrive(Event(10, "inbox", "a", 1, "@我 事项一"))
        engine.arrive(Event(20, "inbox", "b", 1, "@我 事项二"))
        engine.flush(210)
        engine.arrive(Event(220, "organizer", "gate", 2, "取消"))
        self.assertEqual([c.key for c in engine.take(220).cards], ["a"])
        self.assertEqual([c.key for c in engine.take(220).cards], ["b"])

    def test_splitting_does_not_let_a_later_message_jump_the_queue(self):
        engine = wait_each.WaitEachEngine()
        engine.arrive(Event(0, "inbox", "a", 1, "@我 事项一"))
        engine.arrive(Event(20, "inbox", "b", 1, "@我 事项二"))
        engine.flush(200)
        engine.arrive(Event(210, "group", "c", 1, "@我 事项三"))
        order = [engine.take(220).cards[0].key for _ in range(3)]
        self.assertEqual(order, ["a", "b", "group/c"])
