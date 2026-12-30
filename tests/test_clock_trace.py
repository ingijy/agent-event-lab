import copy
import json
from pathlib import Path
import unittest

from eventlab.domain import Event
from eventlab.model import Reply
from experiments.run_joint import METHODS, run_case, recover


def provider(job):
    value = '{"show":[1]}' if job.kind == "event" else "参考通知"
    return Reply(value, 1, (20, 7), "stop")


class TraceTests(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "joint-summary.json").is_file(),
        "Archive required: joint-summary.json",
    )
    def test_every_published_result_reconstructs_from_the_captured_clock(self):
        from experiments.analyze_joint import summarize
        folder = Path(__file__).resolve().parents[1] / "evidence"
        saved = json.loads((folder / "joint-summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summarize(folder / "joint-8b.jsonl"), saved)

    def setUp(self):
        self.events = [Event(0, "organizer", "gate", 1, "北门"), Event(0, "chat", "question", 1, "去哪？")]
        self.row = json.loads(json.dumps(run_case("delta", self.events, provider, 3)))

    def test_replay_without_a_model_including_inline_delivery(self):
        for method in METHODS:
            trial = json.loads(json.dumps(run_case(method, self.events, provider, 3)))
            self.assertEqual(recover(trial, self.events), trial["run"])

    def test_mutated_delivery_or_request_cannot_validate(self):
        for change in ("answer", "schema", "input", "usage", "timeline", "silent"):
            r = copy.deepcopy(self.row)
            if change == "answer":
                r["attempts"][0]["text"] = "changed"
            if change == "schema":
                r["attempts"][1]["schema_sha256"] = "bad"
            if change == "input":
                r["attempts"][0]["input_sha256"] = "bad"
            if change == "usage":
                r["attempts"][1]["usage"][0] += 1
            if change == "timeline":
                r["timeline"] = []
            if change == "silent":
                r["run"]["notifications"] = []
            with self.subTest(change=change), self.assertRaises(ValueError):
                recover(r, self.events)
