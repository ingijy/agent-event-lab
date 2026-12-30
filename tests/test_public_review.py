"""Validate the stand-alone teaching page against the public, measured records."""
import json
import unittest
from pathlib import Path

from experiments.make_review import EVIDENCE, dataset, render


class PublicReviewTests(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "public-3b-1.jsonl").is_file(),
        "Archive required: public-3b-1.jsonl",
    )
    def test_replay_totals_and_hidden_items(self):
        data = dataset()
        self.assertEqual(len(data["trials"]), 32)
        for model in ("3b", "8b"):
            for tag, protocol in (("1", "index"), ("vote", "vote")):
                source = EVIDENCE / f"public-{model}-{tag}.jsonl"
                for line in source.read_text(encoding="utf-8").splitlines():
                    row = json.loads(line)
                    if row["kind"] != "trial" or row["policy"] == "idle":
                        continue
                    t = data["trials"][f"{row['case']}-{model}-{protocol}-{row['policy']}"]
                    self.assertEqual(t["tokens"], sum(sum(r["usage"]) for r in row["receipts"]))
                    self.assertEqual(t["calls"], len(row["receipts"]))
                    self.assertEqual(t["timely"] + t["late"] + t["missed"], len(data["need"][row["case"]]))
                    self.assertEqual(t["timely"] + t["late"] + t["fp"], len(row["alerts"]))
                    for i, d in enumerate(t["decisions"]):
                        self.assertEqual("reply" in d, f"m-{i}" not in row["excluded"])

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "public-3b-1.jsonl").is_file(),
        "Archive required: public-3b-1.jsonl",
    )
    def test_self_contained(self):
        page = render()
        self.assertNotIn("__PUBLIC_DATA__", page)
        self.assertNotRegex(page.lower(), r"https?://|<script\s+src|fetch\(|localstorage|sendbeacon|xmlhttprequest")
        self.assertIn("after_reveal", page)
        self.assertIn("eventlab-judgments.json", page)
