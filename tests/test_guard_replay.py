"""Regressions for the fixed public replay, not an estimate on fresh activities."""
from collections import Counter
from copy import deepcopy
import unittest

import guard_orders as guard
from lab import orders
from lab.order_guard import exclusion_reason


class TestProjection(unittest.TestCase):
    def setUp(self):
        self.streams, self.labels, self.trials = orders.load()
        self.original = guard.deliveries(self.trials, "R")
        self.removed = guard.exclusions(self.streams, self.original)

    def test_seven_new_orders_and_one_shared_error(self):
        before, boxes = orders.tally(self.streams, self.labels, self.trials)
        edited = guard.project(self.trials, self.removed)
        after, kept = orders.tally(self.streams, self.labels, edited)

        # Independently compare each entire roster, including orders with no writes.
        new, remaining = set(), set()
        for g, group in enumerate(self.labels):
            for n, owners in enumerate(group["targets"], 1):
                h = set(boxes["H", g, n])
                r = set(boxes["R", g, n])
                actual = set(kept["R", g, n])
                self.assertTrue(set(owners) <= actual <= r)
                if h == set(owners) and r != h:
                    new.add((g + 1, n))
                    if actual != h:
                        remaining.add((g + 1, n))
        self.assertEqual(new, {(1, 10), (3, 6), (4, 6), (4, 12), (6, 2), (6, 6), (6, 11)})
        self.assertEqual(remaining, {(3, 6), (4, 6)})
        self.assertEqual(self.original.keys() - guard.deliveries(edited, "R").keys(),
                         {(0, 1, 31), (3, 1, 30), (3, 1, 33), (5, 1, 4), (5, 1, 9), (5, 1, 32)})
        self.assertEqual(Counter(self.original[k] for k in self.removed), {"push": 4, "digest": 2})
        self.assertEqual((before["R"]["extra"], before["R"]["exact"]), (21, 51))
        m = after["R"]
        self.assertEqual((m["required"], m["on_time"], m["late"], m["missing"]), (50, 50, 0, 0))
        self.assertEqual((m["extra"], m["exact"], m["orders"]), (15, 57, 72))

    def test_seven_changes_in_model_replies_and_positions(self):
        runs = {(t["arm"], t["scene"], t["role"]): t for t in self.trials}
        only_r = self.original.keys() - guard.deliveries(self.trials, "H").keys()
        self.assertEqual(len(only_r), 7)
        positions = Counter()
        for g, r, event in only_r:
            before, _, h_size = guard.model_reply(runs["H", g, r], event)
            after, slot, r_size = guard.model_reply(runs["R", g, r], event)
            self.assertEqual((before, h_size, after, r_size), ("否", 4, "是", 2))
            positions[slot] += 1
        self.assertEqual(positions, {1: 5, 2: 2})

    def test_unchanged_calls_and_retained_writes(self):
        original = deepcopy(self.trials)
        edited = guard.project(self.trials, self.removed)
        self.assertEqual(self.trials, original)
        for a, b in zip(original, edited, strict=True):
            if a["arm"] == "R":
                a["receipts"] = [r for r in a["receipts"]
                                 if (a["scene"], a["role"], r["event"]) not in self.removed]
            self.assertEqual(a, b)
        calls = [c for t in edited if t["arm"] == "R" for c in t["calls"]]
        self.assertEqual(len(calls), 69)
        self.assertEqual([sum(c["usage"][i] for c in calls) for i in (0, 1)], [6999, 457])

    def test_order_and_channel_are_not_policy_inputs(self):
        changed = {k: "other" for k in reversed(self.original)}
        self.assertEqual(guard.exclusions(self.streams, changed), self.removed)
        # Ask about every possible recipient, even if neither method sent anything.
        all_keys = [(g, r, e) for g in range(6) for r in (0, 1) for e in orders.EVENTS]
        excluded = guard.exclusions(self.streams, all_keys)
        self.assertEqual(len(excluded), 8)
        for g, r, e in excluded:
            self.assertNotIn(r, self.labels[g]["targets"][orders.EVENTS.index(e)])

    def test_each_veto_survives_renaming_but_not_a_new_request(self):
        for g, r, e in self.removed:
            stream = self.streams[g]
            text = stream["texts"][orders.EVENTS.index(e)]
            renamed = text.replace(stream["profiles"][r], "会务专员")
            self.assertEqual(exclusion_reason("会务专员", renamed), self.removed[g, r, e])
            follow_up = renamed.removesuffix("。") + "，请再核实一遍。"
            self.assertIsNone(exclusion_reason("会务专员", follow_up))

    def test_same_number_repaired_does_not_mean_equal_safety(self):
        wanted = {(g, r, e) for g, row in enumerate(self.labels)
                  for e, roles in zip(orders.EVENTS, row["targets"], strict=True) for r in roles}
        wrong = guard.wrong_orders(self.original, wanted)
        new = wrong - guard.wrong_orders(guard.deliveries(self.trials, "H"), wanted)
        self.assertEqual(len(new), 7)
        for removed, broken in [(self.removed, 0), (guard.first_in_pairs(self.trials), 4)]:
            writes = guard.deliveries(guard.project(self.trials, removed), "R")
            failures = guard.wrong_orders(writes, wanted)
            self.assertEqual(len(new - failures), 5)
            self.assertEqual(len(failures - wrong), broken)

    def test_position_shortcut_loses_real_work(self):
        edited = guard.project(self.trials, guard.first_in_pairs(self.trials))
        m = orders.tally(self.streams, self.labels, edited)[0]["R"]
        self.assertEqual((m["extra"], m["exact"], m["on_time"], m["missing"]), (10, 58, 45, 5))
        self.assertEqual(m["tokens"], 7456)

    def test_silence_cannot_remove_the_denominator(self):
        edited = guard.project(self.trials, self.original)
        m = orders.tally(self.streams, self.labels, edited)[0]["R"]
        self.assertEqual((m["extra"], m["required"], m["missing"]), (0, 50, 50))
        self.assertEqual(m["tokens"], 7456)
