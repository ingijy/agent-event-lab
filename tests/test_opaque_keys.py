"""The endpoint may see a task, not experimenters' IDs or subject labels."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from eventlab.domain import Event
from eventlab.model import Job, LocalModel
from experiments.mixed import Mixed
from experiments.check_keys import analyze, jobs, TEXTS
from experiments.record import fingerprint, recorded_job


def mail(key):
    engine = Mixed("change", "会务")
    engine.arrive(Event(180, "inbox", key, 1, "@我 样机演示提前，请到场"))
    return engine.take(180)


class KeyTests(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "keys-8b.jsonl").is_file(),
        "Archive required: keys-8b.jsonl",
    )
    def test_only_the_reference_changes_across_real_controls(self):
        for i, key, job in jobs():
            self.assertEqual(json.loads(job.messages()[1]["content"]),
                             {"observations": [["inbox", key, 1, 180, TEXTS[i]]], "cards": [TEXTS[i]]})
        for model in ("8b", "3b"):
            data = analyze(Path(__file__).resolve().parents[1] / "evidence" / f"keys-{model}.jsonl")
            votes = data["votes"]
            self.assertEqual(votes["routine"], votes["urgent"])
            self.assertEqual([v for n, v, _ in votes["k1"] if n == 2],
                             [0, 0] if model == "8b" else [1, 1])
            self.assertEqual(data["bill"]["known"], 2716 if model == "8b" else 2908)

    def test_compatibility_is_explicit_and_row_ids_are_not_new_inputs(self):
        job = mail("urgent")
        legacy = recorded_job(job, {})
        self.assertEqual(fingerprint(legacy.messages()),
                         "1f03beff78fff821906ceb90c429317baef6536d0ac6061918f8904d296e4716")
        self.assertNotEqual(legacy.messages(), job.messages())
        self.assertEqual(recorded_job(job, {"key_format": "local-v1"}).messages(), job.messages())
        with self.assertRaises(ValueError):
            recorded_job(job, {"key_format": "other"})

    def test_renaming_does_not_convey_hints_on_the_wire(self):
        a, b = mail("urgent"), mail("routine")
        self.assertNotEqual(a.events, b.events)
        self.assertNotEqual(a.cards, b.cards)
        with patch("eventlab.model.http.client.HTTPConnection") as http:
            http.return_value.getresponse.return_value.status = 503
            for job in (a, b):
                with self.assertRaises(RuntimeError):
                    LocalModel("offline", structured=True)(job)
            p, q = (json.loads(c.args[2]) for c in http.return_value.request.call_args_list)
        self.assertEqual(p, q)
        self.assertNotIn("urgent", str(p))
        self.assertEqual(a.select('{"show":[1]}')[0].key, "urgent")
        self.assertEqual(b.select('{"show":[1]}')[0].key, "routine")

    def test_same_subject_same_alias_only_inside_a_request(self):
        rows = (Event(0, "group", "urgent", 1, "清单"),
                Event(1, "group", "maybe", 1, "清单"),
                Event(2, "group", "urgent", 2, "新清单"))
        def aliases(events):
            msg = Job("digest", 3, events).messages()
            return [k for _, k, *_ in json.loads(msg[1]["content"])["observations"]]
        self.assertEqual(aliases(rows), ["k1", "k2", "k1"])
        self.assertEqual(aliases(rows[1:]), ["k1", "k2"])

    def test_arbitrary_chat_key_is_not_part_of_the_question(self):
        a, b = [Job("chat", 0, (Event(0, "chat", key, 1, "哪个门？"),))
                for key in ("old", "new")]
        self.assertEqual(fingerprint(a.messages()), fingerprint(b.messages()))
