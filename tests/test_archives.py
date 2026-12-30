"""Check only public evidence and anonymized arithmetic. No unpublished workload required."""
import json
import unittest
from pathlib import Path

from experiments.corpus import inputs
from experiments.make_review import EVIDENCE
from experiments.record import fingerprint
from experiments.rotation import decisions, job_for, summarize
from experiments.run_roles import EXAMPLE


class ArchiveTests(unittest.TestCase):
    def test_return_to_original_order_even_if_ids_change(self):
        (stream,), _ = inputs(EXAMPLE)
        for i in range(8):
            job = job_for(stream, "index", 0, i)
            self.assertEqual(job.events[0].value, stream["messages"][i])
            request = dict(input_sha256=fingerprint(job.messages()), schema_sha256=fingerprint(job.response_schema()),
                           text='{"show":[1,8]}', usage=[155, 8], finish_reason="stop")
            self.assertEqual(decisions(job, request, i), {i, (i - 1) % 8})

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "rotation-3b.jsonl").is_file(),
        "Archive required: rotation-3b.jsonl",
    )
    def test_public_rotations(self):
        for suffix in ("3b", "8b"):
            stats = summarize(EVIDENCE / f"rotation-{suffix}.jsonl")
            for v in stats.values():
                self.assertEqual(len(v["bits"]), 16)
                self.assertEqual(v["tp"] + v["fn"], 64)
                self.assertEqual(v["repeat_items"], 128)
                self.assertEqual(v["calls"], 32)

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "role-summary.json").is_file(),
        "Archive required: role-summary.json",
    )
    def test_transfer_aggregate_is_balanced(self):
        text = (EVIDENCE / "role-summary.json").read_text(encoding="utf-8")
        self.assertNotRegex(text, r'"(messages_text|profiles|why|need|missed_positions|false_positions|answer|text)"')
        report = json.loads(text)
        total_calls = total_tokens = groups = 0
        for block in report["blocks"].values():
            total_calls += block["calls"]
            total_tokens += block["warmup"]["known"]
            for group in block["rounds"]:
                groups += 1
                for k, v in group.items():
                    total_tokens += v["known"]
                    self.assertEqual(v["known"], v["prompt"] + v["generated"])
                    self.assertEqual(v["known"], v["chat_known"] + v["event_known"])
                    if k == "idle":
                        continue
                    self.assertEqual(v["messages"], 144)
                    self.assertEqual(v["tp"] + v["fn"], 30)
                    self.assertEqual(v["timely"] + v["late"], v["tp"])
                    self.assertLessEqual(v["correct_both"], v["contrast_pairs"])
                    if v["saving"] is not None:
                        self.assertAlmostEqual(v["saving"], 1 - v["known"] / group["each"]["known"], places=5)
        self.assertEqual(groups, 10)
        self.assertEqual(total_calls, report["primary"]["calls"])
        self.assertEqual(total_tokens, report["primary"]["known"])
