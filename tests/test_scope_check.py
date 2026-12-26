"""Historical regressions and artificial failures of the roster comparison."""
from contextlib import redirect_stdout
from io import StringIO
import unittest
from unittest.mock import patch

import guard_orders as guard
from lab import orders
import scope_check as check


class TestHistoricalScope(unittest.TestCase):
    def test_trace_and_actual_changes(self):
        streams, labels, trials = orders.load()
        r = guard.deliveries(trials, "R")
        delta, possible = set(), set()
        for g, stream in enumerate(streams):
            for n, text in enumerate(stream["texts"]):
                expected = set(labels[g]["targets"][n])
                event = orders.EVENTS[n]
                for p in check.MASKS:
                    old, kept, removed = check.review(stream["profiles"], text, p)
                    self.assertTrue(kept <= old <= p)
                    self.assertEqual(kept & expected, p & expected)
                    for i in removed:
                        possible.add((g + 1, n + 1, i))
                        if (g, i, event) in r:
                            delta.add((g + 1, n + 1, i))
        self.assertEqual(delta, {(3, 6, 1), (4, 6, 1), (6, 10, 1)})
        self.assertEqual(possible - delta, {(4, 8, 0)})
        with redirect_stdout(StringIO()):
            self.assertEqual(check.history(), streams)

    def test_redistributing_cost_between_calls_still_fails(self):
        def tamper(trials, removed):
            result = project(trials, removed)
            calls = [c for t in result if t["arm"] == "R" for c in t["calls"]]
            calls[0]["usage"][0] -= 1
            calls[1]["usage"][0] += 1
            return result

        project = guard.project
        with patch.object(guard, "project", side_effect=tamper), redirect_stdout(StringIO()):
            with self.assertRaisesRegex(ValueError, "call, cost"):
                check.history()


class TestCandidateComparison(unittest.TestCase):
    def setUp(self):
        profiles = ["编导", "摄影师"]
        self.key = "开发", 1
        self.target = {self.key: {0}}
        self.masks = {p: check.review(profiles, "编导把草图交给摄影师。", p) for p in check.MASKS}
        self.decisions = {self.key: (frozenset({0, 1}), self.masks)}

    def test_partial_and_empty_upstream_do_not_change_denominators(self):
        for p in check.MASKS:
            _, after, _ = self.masks[p]
            self.assertEqual(after, p & {0})
            m = check.totals({self.key: after}, self.target)
            self.assertEqual((m["required"], m["missing"], m["exact"]), (1, 0 not in p, 0 in p))
        with self.assertRaisesRegex(ValueError, "missing or extra"):
            check.totals({}, self.target)

    def test_no_two_role_roster_leaves_previous_guard_in_place(self):
        for profiles in [["摄影师"], ["摄影师", "编导", "场记"]]:
            before, after, _ = check.review(profiles, "编导把草图交给摄影师。", {0})
            self.assertEqual(before, after)
            self.assertEqual(after, {0})
            self.assertEqual(check.review(profiles, "摄影师不用跟拍。", {0})[1], set())

    def test_loss_in_an_already_wrong_order_is_not_hidden_by_exact_count(self):
        both = frozenset({0, 1})
        self.masks[both] = (both, set(), {0: "bad", 1: "bad"})
        with self.assertRaisesRegex(ValueError, "lost proposed"), redirect_stdout(StringIO()):
            check.compare(self.decisions, self.target)

    def test_loss_outside_mention_baseline_and_new_delivery_both_fail(self):
        for before, final, reason in [({0}, set(), "lost proposed"), ({0}, {0, 1}, "added")]:
            self.masks[frozenset({0})] = (before, final, {})
            with self.assertRaisesRegex(ValueError, reason), redirect_stdout(StringIO()):
                check.compare(self.decisions, self.target)

    def test_invalid_references_and_activity_pairing(self):
        for owners in ([1, 1], [2], [True], ["0"]):
            with self.assertRaisesRegex(ValueError, "invalid reference"):
                check.references([{"name": "开发", "targets": [owners] * 12}])
        with self.assertRaisesRegex(ValueError, "reference mismatch"):
            check.compare(self.decisions, {("其他", 1): {0}})

    def test_correcting_one_end_at_the_expense_of_the_other_fails(self):
        targets = {(i, n): {0} if n == 1 else {0, 1} for i in range(4) for n in (1, 2)}
        before = dict.fromkeys(targets, {0, 1})
        after = dict.fromkeys(targets, {0})
        reasons = dict.fromkeys(targets, {1: check.DONE})
        reasons[0, 5] = {1: check.DONE}
        with self.assertRaisesRegex(ValueError, "insufficient coverage"), redirect_stdout(StringIO()):
            check.paired(before, after, reasons, targets)
