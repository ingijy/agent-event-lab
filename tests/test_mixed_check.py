"""Scoring failures and development regressions, independent of the new sample files."""
from contextlib import redirect_stdout
from io import StringIO
import unittest
from unittest.mock import patch

import mixed_check as check
from lab import orders
from lab.mixed_guard import REFERENCE, REPORT, mixed_reason


class TestMixedScoring(unittest.TestCase):
    def test_neither_a_missing_upstream_candidate_nor_an_empty_box_is_a_success(self):
        row = dict(name="开发", profiles=["美术师", "道具师"], texts=["美术师去道具师那里领箱子。"])
        results = check.predict([row])
        k = "开发", 1
        wanted = {k: {0}}
        for proposed in check.scope.MASKS:
            _, final, _ = check.select(results, wanted, {k: proposed})
            m = check.scope.totals(final, wanted)
            self.assertEqual(final[k], proposed & {0})
            self.assertEqual((m["required"], m["missing"]), (1, int(0 not in proposed)))
        # A bad veto in a subset cannot hide behind the full-roster result.
        results[k][1][frozenset({0})] = ({0}, set(), {0: REFERENCE})
        with self.assertRaisesRegex(ValueError, "lost required"):
            check.select(results, wanted)

    def test_counterfeit_reasons_and_added_recipients_fail(self):
        for before, after, reasons in [({0}, set(), {}), ({0}, {0, 1}, {})]:
            masks = {p: (p, p, {}) for p in check.scope.MASKS}
            masks[frozenset({0})] = (before, after, reasons)
            with self.assertRaisesRegex(ValueError, "bad projection"):
                check.select({1: (frozenset(), masks)}, {1: set()})

    def test_same_total_does_not_excuse_moving_token_cost(self):
        project = check.guard.project

        def corrupt(trials, omitted):
            result = project(trials, omitted)
            calls = [c for t in result if t["arm"] == "R" for c in t["calls"]]
            calls[0]["usage"][0] -= 1
            calls[1]["usage"][0] += 1
            return result

        with patch.object(check.guard, "project", side_effect=corrupt), redirect_stdout(StringIO()):
            with self.assertRaisesRegex(ValueError, "changed call"):
                check.history()

    def test_renaming_alone_cannot_create_a_new_primary_example(self):
        original = check.wording("美术师和道具师都回过邮件了。", ["美术师", "道具师"])
        changed = check.wording("乙岗和甲岗都回过邮件了", ["甲岗", "乙岗"])
        self.assertEqual(original, changed)

    def test_perfect_pairs_alone_cannot_pass(self):
        messages, labels = [], []
        for i in range(24):
            name = f"开发{i}"
            a, b = f"甲岗{i}", f"乙岗{i}"
            primary = [f"{name} 无任务{n}" for n in range(3)]
            primary.extend([f"{name}{a}核对", f"{name}{b}登记", f"{name}{a}{b}交表"])
            pair = [f"{name}{a}{b}前", f"{name}{a}{b}后"]
            messages.append(dict(name=name, profiles=[a, b], texts=primary + pair))
            labels.append(dict(name=name, pair=REFERENCE if i < 12 else REPORT,
                               targets=[[], [], [], [0], [1], [0, 1], [0], [0, 1]]))

        def fix_only_pairs(profiles, text, proposed):
            i = int(profiles[0][2:])
            if text.endswith("前") and 1 in proposed:
                return proposed, proposed - {1}, {1: REFERENCE if i < 12 else REPORT}
            return proposed, proposed, {}

        with patch.object(check, "locked", side_effect=[messages, labels]), \
                patch.object(check, "review", side_effect=fix_only_pairs), redirect_stdout(StringIO()):
            with self.assertRaisesRegex(ValueError, "insufficient coverage"):
                check.fresh([])


class TestMixedDevelopment(unittest.TestCase):
    def test_two_misses_of_the_roster_can_be_one_wrong_order(self):
        streams = check.scope.read_locked("messages.json")
        targets = check.scope.references(check.scope.read_locked("targets.json"))
        old, final, removed = check.select(check.predict(streams), targets)
        key = "天文观测", 10
        self.assertEqual(removed[key], {0: REFERENCE, 1: REPORT})
        keys = [k for k in targets if k[1] > 6]
        self.assertEqual(sum(len(removed[k]) for k in keys), 13)
        self.assertEqual(sum(old[k] != targets[k] for k in keys), 32)
        self.assertEqual(sum(final[k] != targets[k] for k in keys), 22)
        with redirect_stdout(StringIO()):
            check.development()
            check.history()

    def test_preserve_follow_ups_even_without_repeating_either_name(self):
        old = orders.load()[0] + check.scope.read_locked("messages.json")
        for row in old:
            a, b = row["profiles"]
            for text in row["texts"]:
                for who, peer in [(a, b), (b, a)]:
                    if mixed_reason(who, text, peer):
                        for tail in ("，记得交回执。", "，两人各报一个数。", "。请再查一次。", "是否属实", "吗？"):
                            changed = text.removesuffix("。") + tail
                            self.assertIsNone(mixed_reason(who, changed, peer), changed)
