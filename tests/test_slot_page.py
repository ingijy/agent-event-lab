"""An offline teaching view must carry the same negative cases as the recorded trials."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from experiments.make_slot import render
from experiments.analyze_split import analyze
from experiments.report_roles import read


class PageTests(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "yield-8b.jsonl").is_file(),
        "Archive required: yield-8b.jsonl",
    )
    def test_records_and_paired_deadlines(self):
        doc = render()
        raw = doc.split('<script id="records" type="application/json">')[1].split("</script>")[0]
        d = json.loads(raw)
        self.assertEqual(len(d["trials"]), 28)
        self.assertTrue(all(set(m) == set("WYABC") for m in d["trials"]))
        a = d["trials"][2]
        self.assertEqual((a["W"]["done"], a["Y"]["done"]), (1108, 328))
        self.assertEqual(a["Y"]["alerts"], {"2": 1649, "8": 1649})
        self.assertEqual((a["Y"]["timely"], a["Y"]["missing"]), (1, 1))
        self.assertEqual([sum(t[k]["fp"] for t in d["trials"]) for k in "ABC"], [14, 42, 42])
        self.assertEqual(sum(t["Y"]["missing"] for t in d["trials"]), 20)
        for v in ("fetch(", "localStorage", "innerHTML"):
            self.assertNotIn(v, doc)

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "split-public-8b.jsonl").is_file(),
        "Archive required: split-public-8b.jsonl",
    )
    def test_invalidated_segment_cannot_keep_its_charges_and_pass(self):
        p = Path(__file__).resolve().parents[1] / "evidence" / "split-public-8b.jsonl"
        records, sha = read(p)
        t = next(t for t in records if t["kind"] == "trial" and t["split"] == "C")
        t["split"] = "B"
        with patch("experiments.analyze_split.read", return_value=(records, sha)), self.assertRaises(ValueError):
            analyze(p)
