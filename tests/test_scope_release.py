"""Post-run regression checks. These do not define the acceptance thresholds."""
from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
import unittest

import scope_check as check
from lab.assignment import scope_reason


class TestFrozenSample(unittest.TestCase):
    def test_whole_sample_and_each_predefined_section(self):
        streams = check.read_locked("messages.json")
        decisions = check.predict(streams, check.orders.load()[0])
        targets = check.references(check.read_locked("targets.json"))
        self.assertEqual(Counter(map(len, targets.values())), {0: 36, 1: 72, 2: 36})
        with redirect_stdout(StringIO()):
            before, after, reasons = check.compare(decisions, targets)
            check.paired(before, after, reasons, targets)
        self.assertEqual(Counter(why for row in reasons.values() for why in row.values()),
                         {check.DONE: 14, check.HANDOFF: 15})
        fixed = Counter(name for (name, n) in targets if before[name, n] != after[name, n])
        self.assertEqual((len(fixed), sum(fixed.values())), (12, 29))

        # Use full recipient sets. There can be two extras on one wrong order.
        for start, end, expected in [(1, 4, (72, 24, 7, 24, 41)),
                                     (5, 6, (24, 24, 12, 0, 12)),
                                     (7, 12, (48, 39, 39, 40, 40)),
                                     (1, 12, (144, 87, 58, 64, 93))]:
            section = {k: v for k, v in targets.items() if start <= k[1] <= end}
            a, b = (check.totals({k: results[k] for k in section}, section)
                    for results in (before, after))
            self.assertEqual((a["missing"], b["missing"]), (0, 0))
            self.assertEqual((a["required"], a["extra"], b["extra"], a["exact"], b["exact"]),
                             expected)

    def test_new_check_is_invariant_to_renaming_and_defers_on_follow_up(self):
        for s in check.orders.load()[0] + check.read_locked("messages.json"):
            a, b = s["profiles"]
            for text in s["texts"]:
                for who, peer in ((a, b), (b, a)):
                    reason = scope_reason(who, text, peer)
                    renamed = text.replace(who, "甲方职员").replace(peer, "乙方职员")
                    self.assertEqual(scope_reason("甲方职员", renamed, "乙方职员"), reason)
                    if reason:
                        for extra in ("，收到务必核对。", "，两位都要签字。", f"，请{who}一起确认。"):
                            amended = text.removesuffix("。") + extra
                            self.assertIsNone(scope_reason(who, amended, peer), amended)
