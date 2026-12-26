"""Post-run checks of frozen outputs. No change to policy or primary acceptance."""
from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
import re
import unittest

import mixed_check as check


class TestMixedSample(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = check.orders.load()[0] + check.scope.read_locked("messages.json")
        cls.new = check.locked("messages.json")
        results = check.predict(cls.new)
        cls.targets, _ = check.references(check.locked("targets.json"))
        cls.before, cls.after, cls.removed = check.select(results, cls.targets)
        cls.primary = {k for k in cls.targets if k[1] <= 6}

    def counts(self, keys):
        targets = {k: self.targets[k] for k in keys}
        before, after = (check.scope.totals({k: r[k] for k in keys}, targets)
                         for r in (self.before, self.after))
        self.assertEqual((before["missing"], after["missing"]), (0, 0))
        return (len(keys), after["required"], before["extra"], after["extra"],
                before["exact"], after["exact"])

    def test_separate_cohorts(self):
        with redirect_stdout(StringIO()):
            check.fresh(self.old)
        self.assertEqual(self.counts(self.primary), (144, 96, 111, 67, 52, 86))
        self.assertEqual(self.counts(self.targets.keys() - self.primary), (48, 57, 33, 4, 24, 45))
        reasons = Counter(reason for k in self.primary for reason in self.removed[k].values())
        self.assertEqual(reasons, {check.REFERENCE: 20, check.REPORT: 24})
        self.assertEqual(len({k[0] for k in self.primary if self.removed[k]}), 23)
        self.assertEqual({s for (s, n) in self.targets if n == 7 and self.after[s, n] != self.targets[s, n]},
                         {"校园修车", "公益咨询", "旧物交换"})

    def test_unchanged_with_reversed_profiles_or_different_other_recipients(self):
        for s in self.new:
            profiles = s["profiles"]
            for text in s["texts"]:
                full = check.review(profiles, text, {0, 1})[1]
                for p in check.scope.MASKS:
                    reversed_p = {1 - i for i in p}
                    reverse = check.review(profiles[::-1], text, reversed_p)[1]
                    self.assertEqual({1 - i for i in reverse}, full & p, text)

    def test_sensitivity_to_shared_phrasing(self):
        # Compare each primary message with the other 407 orders, including
        # paired challenges. Count a repeated substring only once per order.
        forms = {(s.get("name", g), n): re.sub(r"[^\u4e00-\u9fff@]", "", check.wording(t, s["profiles"]))
                 for g, s in enumerate(self.old + self.new) for n, t in enumerate(s["texts"], 1)}
        self.assertEqual(len(forms), 408)
        for length, expected in [(4, (80, 54, 51, 36, 35, 46)),
                                 (6, (130, 86, 99, 64, 48, 74)),
                                 (8, (138, 93, 108, 67, 48, 80))]:
            spans = {k: {v[i:i + length] for i in range(len(v) - length + 1)} for k, v in forms.items()}
            freq = Counter(s for row in spans.values() for s in row)
            chosen = {k for k in self.primary if spans[k] and all(freq[s] == 1 for s in spans[k])}
            self.assertEqual(self.counts(chosen), expected)
