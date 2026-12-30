import json
from pathlib import Path
import unittest
from unittest.mock import patch

from experiments.analyze_guard import inspect
from experiments.make_live import render
from experiments.report_roles import read


ROOT = Path(__file__).resolve().parents[1] / "evidence"


class EvidenceTests(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "guard-8b.jsonl").is_file(),
        "Archive required: guard-8b.jsonl",
    )
    def test_unchanged_bill_does_not_hide_a_different_prompt_or_an_impossible_release(self):
        trials = [x for x in read(ROOT / "guard-8b.jsonl")[0] if x["kind"] == "trial"]
        record = trials[2]
        old = record["attempts"][0]["input_sha256"]
        record["attempts"][0]["input_sha256"] = "f"*64
        with self.assertRaises(ValueError):
            inspect(record)
        record["attempts"][0]["input_sha256"] = old
        hold = next(h for h in record["run"]["holds"] if h["delay"])
        hold["delay"] = 0
        with self.assertRaises(ValueError):
            inspect(record)

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "live-8b.jsonl").is_file(),
        "Archive required: live-8b.jsonl",
    )
    def test_all_pairs_and_the_unfavorable_orientation_survive_offline_export(self):
        html = render()  # includes full reconstruction of both logged experiments
        published = json.loads(html.split('id="records" type="application/json">')[1].split('</script>')[0])
        self.assertEqual(len(published["guard"]["comparisons"]), 48)
        self.assertEqual(published["guard"]["arms"]["G"]["inverse"]["blocked"], 24)
        b, a = published["groups"]["5000"]["pairs"][0]
        self.assertTrue(b["check"]["seen"])
        self.assertFalse(a["check"]["seen"])
        self.assertEqual(a["check"]["inbox"] - a["check"]["end"], 1)
        self.assertNotIn("fetch(", html)
        self.assertNotIn("localStorage", html)

    def test_page_cannot_close_the_embedded_data_block_with_a_model_string(self):
        with patch("experiments.make_live.dataset", return_value={"reply": "</script><button>fake</button>"}):
            self.assertNotIn("</script><button>", render())
