"""A single trial cannot mix legacy batches with per-answer read boundaries."""
import json
import unittest
from pathlib import Path

from eventlab.cli import fingerprint
from eventlab.domain import Event
from experiments.make_live import EVIDENCE, extract
from experiments.run_joint import outputs, recover
from experiments.run_live import Trace, create, decode


def trial(first, second):
    # Each flush has exactly one question, so either encoding works in isolation.
    trace = Trace(create("B"))
    questions = ("我现在在哪个门？", "我该去哪个门集合？")
    for seq, (question, kind) in enumerate(zip(questions, (first, second), strict=True), 1):
        trace.arrive(Event(7, "chat", "manual", seq, question))
        trace.flush(7)
        answers = trace.prepare_reads(7)
        if kind == "read":
            trace.commit_reads(answers, 7, 7)
        else:
            trace.commit_checked_read(answers, 7, 7, admitted=0)
    return dict(run=outputs(trace), timeline=trace.timeline, attempts=[], error=None,
                stream_sha256=fingerprint(trace.arrivals)), trace.arrivals


class ReplayGenerationTests(unittest.TestCase):
    def test_both_uniform_encodings_replay_the_same_two_answers(self):
        for kind in ("read", "read_one"):
            with self.subTest(kind=kind):
                row, events = trial(kind, kind)
                self.assertEqual(len(row["run"]["chats"]), 2)
                self.assertEqual(recover(row, events, observer=create("B")), row["run"])

    def test_mixing_either_way_is_rejected_before_any_output(self):
        for kinds in (("read", "read_one"), ("read_one", "read")):
            with self.subTest(kinds=kinds):
                row, events = trial(*kinds)
                observer = create("B")
                with self.assertRaisesRegex(ValueError, "mixed read"):
                    recover(row, events, observer=observer)
                self.assertEqual(observer.out["log"], [])

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "live-8b.jsonl").is_file(),
        "Archive required: live-8b.jsonl",
    )
    def test_export_rejects_a_partial_conversion_even_if_the_query_still_matches(self):
        with (EVIDENCE / "live-8b.jsonl").open(encoding="utf-8") as stream:
            row = next(r for r in map(json.loads, stream) if r["kind"] == "trial")
        events = decode(row["stamps"], row["burst"])
        report = dict(known=sum(sum(a["usage"]) for a in row["attempts"]))
        original = extract(row, events, report)
        for i, op in enumerate(row["timeline"]):
            if op[0] == "read":
                count = row["timeline"][i-1][2]
                row["timeline"][i] = ["read_one", *op[1:], count, count]
        self.assertEqual(extract(row, events, report), original)
        last = next(t for t in reversed(row["timeline"]) if t[0] == "read_one")
        last[:] = ["read", *last[1:3]]
        with self.assertRaisesRegex(ValueError, "mixed read"):
            extract(row, events, report)
