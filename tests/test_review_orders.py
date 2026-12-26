"""Check that matched totals cannot hide a change of recipient."""
import unittest

from lab import orders
from review_orders import breakdown


class TestBreakdown(unittest.TestCase):
    def test_same_order_different_unwanted_recipient(self):
        streams, labels, trials = orders.load()
        _, extras = breakdown(streams, labels, trials[::-1])
        before, after = extras["B0"]["push"], extras["R"]["push"]
        self.assertEqual((len(before & after), len(before - after), len(after - before)),
                         (3, 5, 5))
        self.assertIn((2, 0, 31), before - after)
        self.assertIn((2, 1, 31), after - before)
        self.assertEqual(len(extras["R"]["digest"]), 13)

    def test_batch_billed_once(self):
        streams, labels, trials = orders.load()
        call = next(c for t in trials if t["arm"] == "R" for c in t["calls"]
                    if len(c["events"]) > 1 and c["events"][0] in orders.EVENTS)
        call["usage"][0] += 1
        costs, _ = breakdown(streams, labels, trials)
        self.assertEqual(costs["R"], {"orders": 5225, "chat": 2232})
        self.assertEqual(costs["B0"], {"orders": 18858, "other": 17076, "chat": 2232})
        call["events"].append(999)
        with self.assertRaisesRegex(ValueError, "order mapping"):
            breakdown(streams, labels, trials)
