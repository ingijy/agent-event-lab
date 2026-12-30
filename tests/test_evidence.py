"""A valid JSONL table can still be detached from the actual delivered answers."""
from copy import deepcopy
import json
import unittest
from pathlib import Path

from experiments.analyze_roles import audit
from experiments.corpus import inputs
from experiments.make_review import EVIDENCE
from experiments.run_roles import EXAMPLE


class EvidenceTests(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "public-8b-vote.jsonl").is_file(),
        "Archive required: public-8b-vote.jsonl",
    )
    def test_chat_and_dispatch_are_part_of_the_measurement(self):
        data, _ = inputs(EXAMPLE)
        rows = [json.loads(x) for x in (EVIDENCE / "public-8b-vote.jsonl").read_text(encoding="utf-8").splitlines()]
        row = next(r for r in rows if r.get("policy") == "window" and r["case"] == 0)
        def validate(r):
            audit(r, data[0]["messages"], data[0]["profiles"][0], 30, 1, "vote", True)
        validate(row)
        for name, edit in [
            ("misquoted chat", lambda r: r["chats"][0].update(answer="东门")),
            ("backdated alert", lambda r: r["alerts"][0].update(at=220)),
            ("incorrect queue time", lambda r: r["chats"][0].update(wait=1)),
            ("different question", lambda r: r["chats"][0].update(question="新消息？")),
            ("false end", lambda r: r["chats"][0].update(done=1)),
            ("token attribution", lambda r: r["receipts"][0].update(ready=0)),
            ("prompt provenance", lambda r: next(a for a in r["attempts"] if a["kind"] == "chat")
             .update(input_sha256="other")),
        ]:
            altered = deepcopy(row)
            edit(altered)
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate(altered)
