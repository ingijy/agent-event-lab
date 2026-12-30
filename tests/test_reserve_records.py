"""The recorded controls and per-task publication order must be sufficient for offline checking."""
import json
from pathlib import Path
import unittest

from experiments.analyze_reserve import analyze, check_intervals
from experiments.report_roles import read


ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "evidence" / "reserve-public-8b.jsonl"


class ReserveRecordTests(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "reserve-public-8b.jsonl").is_file(),
        "Archive required: reserve-public-8b.jsonl",
    )
    def test_published_control_has_both_costs_and_scheduled_completions(self):
        report = analyze(INPUT, ROOT)
        self.assertEqual(report, json.loads((INPUT.parent / "reserve-public-summary.json").read_bytes()))
        sets = report["datasets"]["example"]
        self.assertEqual(len(sets), 7)
        self.assertEqual(report["total"]["known"], report["idle"]["known"] + report["warmup"]["known"]
                         + sum(r["total"]["known"] for r in sets.values()))
        self.assertTrue(all(p["same_inputs"] for r in sets.values() for p in r["against_open"]))
        self.assertGreater(sets["local-open"]["interactive"]["both_busy"], 0)
        self.assertEqual(sets["local-chat"]["interactive"]["both_busy"], 0)

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "reserve-public-8b.jsonl").is_file(),
        "Archive required: reserve-public-8b.jsonl",
    )
    def test_cannot_relabel_open_load_as_exclusive_chat(self):
        row = next(t for t in read(INPUT)[0] if t["kind"] == "trial" and t["arm"] == "local"
                   and t["policy"] == "open" and t["dataset"] == "example")
        check_intervals(row, "open")
        with self.assertRaises(ValueError):
            check_intervals(row, "chat")
        row["peak_client"] = 1
        with self.assertRaises(ValueError):
            check_intervals(row, "open")
