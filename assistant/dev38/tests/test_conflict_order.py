"""Regression tests for conflict evidence whose issued time must not move backwards."""
import unittest

from eventlab.domain import Event, State, VERIFY


class ConflictTimeTests(unittest.TestCase):
    def setUp(self):
        self.state = State()
        self.state.apply(Event(0, "screen", "gate", 8, "南门"))
        self.state.apply(Event(100, "group", "gate", 1, "北门"))
        self.assertEqual(self.state.conflict_at, 100)
        self.assertEqual(self.state.cards["gate"].text, VERIFY)

    def test_lower_issued_same_version_conflict_cannot_erase_later_conflict(self):
        card, _ = self.state.apply(Event(110, "screen", "gate", 8, "东门", issued=0))
        self.assertIsNone(card)
        self.assertEqual(self.state.conflict_at, 100)
        self.assertEqual(self.state.context("哪个门？"), "集合地点有冲突，请核实。")
        # The prior implementation lowered conflict_at to 0 and then accepted this.
        self.state.apply(Event(120, "organizer", "gate", 1, "西门", issued=50))
        self.assertEqual(self.state.conflict_at, 100)
        self.assertEqual(self.state.context("哪个门？"), "集合地点有冲突，请核实。")

    def test_record_at_the_conflict_time_still_does_not_resolve(self):
        self.state.apply(Event(120, "organizer", "gate", 1, "西门", issued=100))
        self.assertEqual(self.state.conflict_at, 100)
        self.assertEqual(self.state.context("哪个门？"), "集合地点有冲突，请核实。")

    def test_strictly_later_record_resolves_conflict(self):
        self.state.apply(Event(120, "organizer", "gate", 1, "西门", issued=101))
        self.assertIsNone(self.state.conflict_at)
        self.assertEqual(self.state.context("哪个门？"), "集合地点为西门。")

    def test_same_version_conflict_without_prior_conflict_is_still_recorded(self):
        state = State()
        state.apply(Event(0, "screen", "gate", 8, "南门"))
        state.apply(Event(10, "screen", "gate", 8, "东门", issued=5))
        self.assertEqual(state.conflict_at, 5)
        self.assertEqual(state.cards["gate"].text, VERIFY)


if __name__ == "__main__":
    unittest.main()
