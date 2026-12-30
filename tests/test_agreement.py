"""An agreement between two independent sources must not erase either source."""
import unittest

from eventlab.domain import Event, State, VERIFY
from eventlab.runtime import simulate
from experiments.conflict_orders import agreement_orders


class AgreementTests(unittest.TestCase):
    def test_all_distinct_corrections_with_two_agreeing_sources(self):
        self.assertEqual(agreement_orders(), {
            t: dict(total=80, answer_wrong=0, card_wrong=0, time_wrong=0, order_sensitive_pairs=0)
            for t in (50, 100, 101)})

    def test_neither_inflight_nor_direct_can_announce_the_contested_gate(self):
        for order in (("screen", "organizer"), ("organizer", "screen")):
            initial = [Event(110, who, "gate", 1, "取消", 100) for who in order]
            for issued in (50, 100):
                stream = initial + [Event(140, "organizer", "gate", 2, "东门", issued),
                                    Event(150, "chat", "q", 1, "现在去哪个门？")]
                for method in ("direct", "stable", "hybrid", "rule_first"):
                    with self.subTest(order=order, issued=issued, method=method):
                        run = simulate(stream, method=method, service=400, facts=True)
                        self.assertEqual(run["chats"][0]["answer"], VERIFY+"。")
                        self.assertEqual([r["display"] for r in run["notifications"]], [VERIFY])

    def test_same_authority_backdated_direction_needs_new_evidence(self):
        for source in ("screen", "organizer"):
            state = State()
            state.apply(Event(100, source, "gate", 1, "取消"))
            state.apply(Event(110, source, "gate", 2, "东门", 50))
            self.assertEqual(state.conflict_at, 100)
            state.apply(Event(120, source, "gate", 3, "北门", 100))
            self.assertEqual(state.context("门"), VERIFY+"。")
            state.apply(Event(130, source, "gate", 4, "北门", 101))
            self.assertEqual(state.context("门"), "集合地点为北门。")

    def test_historical_regression_cannot_invalidate_a_strictly_newer_fact(self):
        state = State()
        state.apply(Event(100, "screen", "gate", 1, "南门"))
        state.apply(Event(101, "organizer", "gate", 1, "取消"))
        card, _ = state.apply(Event(102, "screen", "gate", 2, "东门", 50))
        self.assertIsNone(card)
        self.assertIsNone(state.conflict_at)
        self.assertEqual(state.context("门"), "地点尚未确认。")

    def test_same_time_same_origin_still_obeys_version_unless_peer_disagrees(self):
        state = State()
        state.apply(Event(100, "screen", "gate", 1, "南门"))
        state.apply(Event(110, "screen", "gate", 2, "东门", 100))
        self.assertEqual(state.context("门"), "集合地点为东门。")
        duplicate, _ = state.apply(Event(120, "screen", "gate", 2, "东门", 100))
        self.assertIsNone(duplicate)
        self.assertIsNone(state.conflict_at)
