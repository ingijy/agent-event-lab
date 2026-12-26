"""Small constructed controls. No checkout of the experiment is needed."""
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from check_orders import budget, evidence, recount, savings_without


def trial(arm, role, end=None, cost=10):
    return {
        "arm": arm, "scene": 0, "role": role,
        "orders": [{"event": 4, "sent": 1}],
        "calls": [{"events": [4], "kind": "event", "usage": [cost, 1]},
                  {"events": [7], "kind": "event", "usage": [2, 1]},
                  {"events": [8], "kind": "chat", "usage": [3, 1]}],
        "receipts": [] if end is None else [{"event": 4, "channel": "push", "end": end}],
    }


class TestReview(unittest.TestCase):
    def test_integer_budget(self):
        self.assertEqual(budget(38166, 7456), (177, 222))
        self.assertEqual(budget(100, 20), (0, 1))
        for added, passes in [(221, True), (222, False)]:
            self.assertEqual(5 * (7456 + added) <= 38166 + added, passes)

    def test_one_wrong_order_can_have_two_extra_recipients(self):
        runs = [trial("B0", r) for r in (0, 1)] + [trial("R", r, 100) for r in (0, 1)]
        result = recount(runs, [[[]]])
        self.assertEqual((result.wrong_orders, len(result.paired("push")[2])), (1, 2))
        self.assertEqual(result.costs["R"], {"group": 22, "event": 6, "chat": 8})

    def test_wrong_recipient_changes_on_the_same_order(self):
        runs = [trial("B0", 0, 10), trial("B0", 1), trial("R", 0), trial("R", 1, 10)]
        result = recount(runs, [[[]]])
        self.assertEqual(result.paired("push"), (set(), {(0, 0, 4)}, {(0, 1, 4)}))
        self.assertEqual(result.paired("digest"), (set(), set(), set()))

    def test_same_delivery_in_different_channels_is_not_shared(self):
        original = trial("B0", 0, 10)
        original["receipts"][0]["channel"] = "digest"
        result = recount([original, trial("R", 0, 10)], [[[]]])
        self.assertEqual(result.paired("push"), (set(), set(), {(0, 0, 4)}))
        self.assertEqual(result.paired("digest"), (set(), {(0, 0, 4)}, set()))

    def test_due_time_and_recipient_identity_are_separate(self):
        runs = [trial("B0", r) for r in (0, 1)]
        runs += [trial("R", 0, 3001), trial("R", 1, Decimal("3001.0001"))]
        result = recount(runs, [[[0, 1]]])
        self.assertEqual((result.required, result.on_time, result.wrong_orders), (2, 1, 0))
        self.assertEqual(result, recount(list(reversed(runs)), [[[0, 1]]]))

    def test_remove_the_same_activity_from_both_methods(self):
        scenes = {"B0": {0: 40, 1: 60, 2: 80}, "R": {2: 17, 0: 7, 1: 13}}
        self.assertEqual(list(savings_without(scenes, 1)), [(140, 30), (120, 24), (100, 20)])

    def test_modified_evidence_is_rejected(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "evidence" / "orders"
            path.mkdir(parents=True)
            (path / "runs.jsonl").write_bytes(b"{}\n")
            with self.assertRaisesRegex(ValueError, "runs.jsonl"):
                evidence(Path(folder), "runs.jsonl")
