"""P0 accounting regressions for the real-model experiment summarizer."""
import copy
import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "experiments/2026-12-25-local-model/data"


def load_summary_module():
    path = ROOT / "experiments/2026-12-25-local-model/summarize.py"
    spec = importlib.util.spec_from_file_location("local_replay_summary", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SUMMARY = load_summary_module()


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class SummaryAccountingTests(unittest.TestCase):
    def test_first_round_empty_candidate_counts_are_recovered_from_raw_receipts(self):
        result = SUMMARY.summarize(DATA / "matrix-llama31-8b-r1.jsonl")
        got = {m: result["methods"][m]["empty_event_calls"] for m in ("direct", "batch", "delta", "hybrid")}
        self.assertEqual(got, {"direct": 138, "batch": 4, "delta": 0, "hybrid": 0})

    def test_failed_run_is_planned_and_kept_as_unknown_cost(self):
        raw = rows(DATA / "matrix-llama31-8b-r2.jsonl")
        good = copy.deepcopy(next(r for r in raw if r["method"] == "delta" and r["status"] == "ok"))
        failed = {"scene": "change", "method": "delta", "status": "error", "error": "timeout",
                  "raw_model_calls": [{"kind": "event", "card_count": 1, "usage": None}]}
        out = SUMMARY.summarize_rows([good, failed])
        a = out["methods"]["delta"]
        self.assertEqual((a["planned"], a["completed"], a["failed"]), (2, 1, 1))
        self.assertGreaterEqual(a["missing_usage"], 1)
        self.assertEqual(a["calls"], len(good["raw_model_calls"]) + 1)
        self.assertIsNone(a["tokens"])
        self.assertFalse(a["cost_complete"])
        self.assertFalse(a["quality_complete"])

    def test_missing_usage_in_completed_run_does_not_become_zero_tokens(self):
        raw = rows(DATA / "matrix-llama31-8b-r2.jsonl")
        good = copy.deepcopy(next(r for r in raw if r["method"] == "delta" and r["status"] == "ok"))
        good["raw_model_calls"][0]["usage"] = None
        out = SUMMARY.summarize_rows([good])
        a = out["methods"]["delta"]
        self.assertEqual((a["planned"], a["completed"], a["failed"]), (1, 1, 0))
        self.assertEqual(a["missing_usage"], 1)
        self.assertIsNone(a["tokens"])
        self.assertFalse(a["cost_complete"])
        self.assertTrue(a["quality_complete"])

    def test_historical_summary_was_missing_empty_counts_only_because_cards_absent(self):
        raw = rows(DATA / "matrix-llama31-8b-r1.jsonl")
        first = next(r for r in raw if r["method"] == "direct")
        self.assertTrue(all("cards" not in c for c in first["run"]["calls"]))
        self.assertTrue(any(c["kind"] == "event" and c["card_count"] == 0
                            for c in first["raw_model_calls"]))

    def test_when_neither_source_has_card_counts_the_aggregate_is_unknown(self):
        raw = rows(DATA / "matrix-llama31-8b-r1.jsonl")
        row = copy.deepcopy(next(r for r in raw if r["method"] == "direct"))
        del row["raw_model_calls"]
        out = SUMMARY.summarize_rows([row])
        a = out["methods"]["direct"]
        self.assertIsNone(a["empty_event_calls"])
        self.assertIsNone(a["event_calls"])


if __name__ == "__main__":
    unittest.main()
