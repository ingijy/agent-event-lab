"""Secondary arithmetic over released aggregates and replays. No hidden files or inference."""
from contextlib import redirect_stdout
from io import StringIO
import json
import unittest
from pathlib import Path

from experiments.audit_dialogue import report
from experiments.make_review import EVIDENCE
from experiments.ocr_time import analyze, counterexample


class ValidatedRuns(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "dialogue-8b.jsonl").is_file(),
        "Archive required: dialogue-8b.jsonl",
    )
    def test_open_task_contracts(self):
        with redirect_stdout(StringIO()) as buf:
            report(EVIDENCE / "dialogue-8b.jsonl")
        self.assertIn("split True exact / 6 4 quotes / 4 4 substitutions 0", buf.getvalue())
        self.assertIn("split False exact / 6 0 quotes / 4 4 substitutions 2", buf.getvalue())

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "board-windows-r2.jsonl").is_file(),
        "Archive required: board-windows-r2.jsonl",
    )
    def test_captured_and_received_are_distinct_without_a_local_ocr_engine(self):
        with redirect_stdout(StringIO()):
            analyze(EVIDENCE / "board-windows-r2.jsonl")
        for lag in (129, 130, 131, 215):
            answer, final, deliveries = counterexample("OPEN DAY SOUTH GATE REV 8", lag, True)
            self.assertEqual((answer, final, deliveries), ("集合地点为北门。", "集合地点为北门。", ["集合地点为北门"]))
        answer, final, deliveries = counterexample("OPEN DAY SOUTH GATE REV 8", 215, False)
        self.assertIn("北门", answer)
        self.assertIn("南门", final)
        self.assertEqual(deliveries, ["集合地点为南门"])

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "transfer-summary.json").is_file(),
        "Archive required: transfer-summary.json",
    )
    def test_cost_totals_gates_and_anonymous_transitions(self):
        summary, pairs = (json.loads((EVIDENCE / filename).read_text(encoding="utf-8"))
                          for filename in ("transfer-summary.json", "transfer-pairs.json"))
        self.assertNotRegex(json.dumps([summary, pairs]), r'"(text|answer|why|need|profiles|missed_positions|false_positions)"')
        comparisons = 0
        self.assertEqual(set(summary["sessions"]), {"forward", "reverse", "dual"})
        for process, group in summary["sessions"].items():
            self.assertEqual(group["sha256"], pairs[process]["sha256"])
            for field in ("calls", "known", "prompt", "generated"):
                charged = group["warmup"][field] + group["idle"][field]
                charged += sum(v[field] for fmt in ("vote", "owner") for v in group[fmt].values())
                self.assertEqual(charged, group["all_calls"][field])
            for fmt in ("vote", "owner"):
                base = group[fmt]["each"]
                for m, s in group[fmt].items():
                    self.assertEqual(s["messages"], 144)
                    self.assertEqual(s["tp"] + s["fn"], summary["expected"])
                    self.assertEqual(s["tp"], s["timely"] + s["late"])
                    self.assertEqual(s["known"], s["event_known"] + s["chat_known"])
                    if m == "each":
                        continue
                    comparisons += 1
                    diff = pairs[process][fmt][m]
                    self.assertEqual(s["fn"], base["fn"] + diff["lost"] - diff["gained"])
                    self.assertEqual(s["fp"], base["fp"] + diff["new_false"] - diff["avoided_false"])
                    self.assertEqual(s["timely"], base["timely"] + diff["gained_timely"]
                                     - diff["timely_to_late"] - diff["timely_to_missed"])
                    self.assertAlmostEqual(s["saving"], 1 - s["known"]/base["known"], places=5)
                    if m in summary["gates"]:
                        self.assertEqual(s["lost_before_review"], summary["expected"] - summary["gates"][m]["admitted_tp"])
                    self.assertEqual(s["meets_joint_check"], s["valid_for_ratio"] and base["valid_for_ratio"]
                                     and s["known"] * 5 <= base["known"] and s["fn"] <= base["fn"]
                                     and s["fp"] <= base["fp"] and s["timely"] >= base["timely"])
        self.assertEqual(comparisons, 24)
