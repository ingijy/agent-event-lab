"""Loss of a vote is a measurement failure, not an implicit no."""
import itertools
import json
from pathlib import Path
import unittest

from eventlab.triage import Review, TASK
from experiments.codec import EncodingTrial, Flags
from experiments.mixed import stream
from experiments.analyze_mixed import analyze
from experiments.codec_metrics import encounters
from experiments.report_roles import read


def collect(arm, encoding, count):
    subject = EncodingTrial(arm, "制图", encoding)
    events = stream(["请制图负责人复核图纸"] * count)
    for e in events:
        subject.arrive(e)
        subject.flush(e.at)
        if subject.reads:
            subject.commit_reads(subject.prepare_reads(e.at), e.at, e.at)
    subject.flush(4000)
    return [subject.take(4000) for _ in range(len(subject.pending))]


class CodecTests(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "codec-public-8b.jsonl").is_file(),
        "Archive required: codec-public-8b.jsonl",
    )
    def test_a_slower_question_may_arrive_after_all_background_work(self):
        rows, _ = read(Path(__file__).resolve().parents[1] / "evidence" / "codec-public-8b.jsonl")
        sample = {r["encoding"]: encounters(r) for r in rows if r["kind"] == "trial"
                  and r["arm"] == "local" and r["case"] == 1}
        self.assertEqual(sample["vote"][2090], (0, 0, 144, 144, True))
        self.assertEqual(sample["bool"][2090], (0, 11, 180, 191, True))
        self.assertTrue(all(pair[590][0] == 1 and pair[590][-1] for pair in sample.values()))

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "codec-public-8b.jsonl").is_file(),
        "Archive required: codec-public-8b.jsonl",
    )
    def test_valid_json_can_still_reject_every_positive_in_the_public_example(self):
        root = Path(__file__).resolve().parents[1]
        path = root / "evidence" / "codec-public-8b.jsonl"
        with self.assertRaises(ValueError):
            analyze(path, root)  # cannot pass off the two formats as one experimental arm
        saved = json.loads((root / "evidence" / "codec-public-summary.json").read_bytes())
        self.assertEqual(analyze(path, root, codec=True), saved)
        results = saved["datasets"]["example"]["methods"]["bool"]
        self.assertEqual(results["change"]["group"]["fn"], 6)
        self.assertEqual(results["change"]["group"]["tp"], 0)
        self.assertGreater(results["filter"]["relative"]["savings"], .8)
        self.assertFalse(results["filter"]["relative"]["meets_count_and_cost"])

    def test_only_the_review_response_contract_changes(self):
        for arm in ("change", "local", "filter"):
            a, b = (collect(arm, kind, 13) for kind in ("vote", "bool"))
            for vote, flags in zip(a, b, strict=True):
                if isinstance(vote, Review):
                    self.assertIsInstance(flags, Flags)
                    self.assertEqual(vars(vote), vars(flags))
                    self.assertEqual(vote.messages()[1], flags.messages()[1])
                    self.assertTrue(flags.messages()[0]["content"].startswith(TASK))
                    self.assertEqual(flags.response_schema()["maxItems"], len(vote.events))
                else:
                    self.assertEqual(vote.messages(), flags.messages())
                    self.assertEqual(vote.response_schema(), flags.response_schema())

    def test_every_bit_pattern_maps_to_the_same_original_cards(self):
        for count in range(1, 9):
            a, b = (next(j for j in collect("local", kind, count) if isinstance(j, Review))
                    for kind in ("vote", "bool"))
            for mask in itertools.product([False, True], repeat=count):
                numbered = {str(i): "是" if flag else "否" for i, flag in enumerate(mask, 1)}
                self.assertEqual(a.select(json.dumps(numbered)), b.select(json.dumps(mask)))

    def test_fail_closed_on_partial_and_coerced_outputs(self):
        job = next(j for j in collect("local", "bool", 2) if isinstance(j, Review))
        for output in ("{}", "null", "[true]", "[1,0]", "[false, true, false]", '["是","否"]', "true,false"):
            with self.assertRaises(ValueError):
                job.select(output)
