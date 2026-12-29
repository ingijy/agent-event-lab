"""Negative evidence controls for the retrospective r2 versus wait_each comparison."""
from copy import deepcopy
from importlib import import_module
import unittest

audit = import_module("experiments.2026-12-25-lifecycle.analyze_wait")


class WaitEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = [r for r in audit.read(audit.WE) if r["repeat"] == 0]

    def test_failure_or_missing_scene_does_not_shrink_the_denominator(self):
        failed = deepcopy(self.rows)
        failed[0]["status"] = "error"
        for rows in (failed, self.rows[1:], self.rows[:-1] + self.rows[:1]):
            with self.subTest(first=rows[0]["status"]), self.assertRaises(ValueError):
                audit.totals(rows, "wait_each")

    def test_receipts_and_metrics_are_verified(self):
        for change in [
            lambda r: r["raw_model_calls"][0].update(usage=[1, 1]),
            lambda r: r.update(stream_sha256="wrong"),
            lambda r: r["metrics"].update(total_tokens=1),
            lambda r: r["run"]["calls"][0].update(usage=None),
        ]:
            rows = deepcopy(self.rows)
            change(rows[0])
            with self.assertRaises(ValueError):
                audit.totals(rows, "wait_each")

    def test_incomplete_meaning_even_when_billing_is_complete(self):
        results = audit.totals(self.rows, "wait_each")
        self.assertEqual((results["invalid"], results["tokens"]), (1, 2991))
        self.assertFalse(results["valid_for_ratio"])
