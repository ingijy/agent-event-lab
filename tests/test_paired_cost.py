import unittest

from experiments.paired_cost import changes


class CostPairsTests(unittest.TestCase):
    def test_equal_headlines_can_hide_a_different_failure(self):
        truth = {1, 2, 3, 4}
        d = changes(truth, {1: 100, 2: 300, 4: 1510, 5: 60}, {1: 1510, 3: 100, 4: 1500, 6: 30})
        self.assertEqual(d, dict(lost=1, gained=1, new_false=1, avoided_false=1,
                                 timely_to_missed=1, timely_to_late=1, gained_timely=2))
        self.assertEqual(changes(truth, {1: 1500}, {1: 1501})["timely_to_late"], 1)

    def test_no_contact_is_not_an_improvement_if_both_are_silent(self):
        self.assertFalse(any(changes({1}, {}, {}).values()))
        self.assertEqual(changes(set(), {}, {3: 0})["new_false"], 1)
