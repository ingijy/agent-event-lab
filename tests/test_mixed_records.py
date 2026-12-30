import json
from pathlib import Path
import unittest

from experiments.analyze_mixed import analyze, contrast, evaluate
from experiments.report_roles import read
from experiments.run_mixed import prepare, schedule


ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "evidence" / "mixed-public-8b.jsonl"


class MixedRecordsTests(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "mixed-public-8b.jsonl").is_file(),
        "Archive required: mixed-public-8b.jsonl",
    )
    def test_public_reference_preserves_misses_expiry_and_both_denominators(self):
        result = analyze(RECORD, ROOT)
        expected = json.loads((RECORD.parent / "mixed-public-summary.json").read_text(encoding="utf-8"))
        self.assertEqual(result, expected)
        methods = result["datasets"]["example"]["methods"]
        self.assertEqual(methods["raw"]["parts"]["empty"]["calls"], 22)
        self.assertEqual(methods["priority"]["timing"]["qualified"], 2)
        self.assertEqual(methods["priority"]["timing"]["fresh_in_time"], 4)
        self.assertEqual(methods["filter"]["group"]["fn"], 1)
        self.assertGreater(methods["filter"]["relative"]["raw"]["savings"], .8)
        self.assertLess(methods["filter"]["relative"]["change"]["savings"], .8)
        self.assertFalse(methods["filter"]["relative"]["raw"]["meets_count_and_cost"])

    def test_threshold_is_exact_not_rounded_and_bad_delivery_can_veto_a_saving(self):
        ref = dict(group=dict(fn=0, fp=0, in_time=2), timing=dict(fresh_in_time=3, wrong=0, missing=0),
                   user=dict(facts=3, exact=2), total=dict(known=10_000_000))
        cheap = dict(ref, total=dict(known=2_000_000))
        self.assertTrue(contrast(cheap, ref)["meets_count_and_cost"])
        self.assertFalse(contrast(dict(cheap, total=dict(known=2_000_001)), ref)["meets_count_and_cost"])
        for change in (dict(group=dict(ref["group"], fp=1)), dict(user=dict(ref["user"], exact=1)),
                       dict(timing=dict(ref["timing"], fresh_in_time=2))):
            self.assertFalse(contrast(dict(cheap, **change), ref)["meets_count_and_cost"])

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "mixed-public-8b.jsonl").is_file(),
        "Archive required: mixed-public-8b.jsonl",
    )
    def test_equal_total_does_not_allow_swapping_different_prompts_or_removing_a_push(self):
        _, _, _, role, events = next(schedule(prepare("example", ROOT)))
        trial = read(RECORD)[0][3]
        first, second = trial["attempts"][:2]
        first["input_sha256"], second["input_sha256"] = second["input_sha256"], first["input_sha256"]
        with self.assertRaises(ValueError):
            evaluate(trial, events, role, set())
        trial = read(RECORD)[0][3]
        trial["run"]["notifications"].pop()
        with self.assertRaises(ValueError):
            evaluate(trial, events, role, set())
