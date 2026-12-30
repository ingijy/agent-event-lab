"""Validate the contrast on the wire without opening a socket."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from eventlab.model import LocalModel
from experiments.single_choice import ROOT, BUDGET, analyze, build, decode, order, pair, prepare


class SingleChoiceTests(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "single-choice-8b.jsonl").is_file(),
        "Archive required: single-choice-8b.jsonl",
    )
    def test_public_answers_and_missing_pairs_are_recoverable(self):
        folder = ROOT / "evidence"
        data = analyze(folder / "single-choice-8b.jsonl")
        self.assertEqual(data, json.loads((folder / "single-choice-summary.json").read_bytes()))
        valid = [sum(t["valid"] for t in data["table"] if t["schema"] == on) for on in (True, False)]
        self.assertEqual(valid, [96, 63])
        self.assertEqual([t["tp"] for t in data["table"] if t["schema"] and not t["inverted"]], [0, 0, 8])

    def test_reverse_walk_and_assignment(self):
        rows = list(order())
        self.assertEqual(len(rows) + 1, BUDGET)
        side = len(rows) // 2
        self.assertEqual(len({tuple(c.values()) for c in rows[:side]}), side)
        self.assertEqual([dict(c, repeat=1) for c in rows[:side]], rows[side:][::-1])

    def test_response_constraint_is_the_only_difference_on_wire(self):
        example, = prepare("example", ROOT)["example"]
        cell = next(order())
        plain = build(example, cell)
        invert = build(example, dict(cell, invert=True))
        self.assertEqual(plain.messages()[1], invert.messages()[1])
        self.assertEqual(plain.response_schema(), invert.response_schema())
        self.assertEqual(plain.messages()[0]["content"].replace("写true，否则写false", "写false，否则写true"),
                         invert.messages()[0]["content"])
        with patch("eventlab.model.http.client.HTTPConnection") as http:
            http.return_value.getresponse.return_value.status = 503
            for structured in (True, False):
                with self.assertRaises(RuntimeError):
                    LocalModel("offline", structured=structured)(plain)
            on, off = (json.loads(c.args[2]) for c in http.return_value.request.call_args_list)
        self.assertEqual(on.pop("response_format")["json_schema"]["schema"], plain.response_schema())
        self.assertEqual(on, off)
        self.assertNotIn("response_format", off)

    def test_reject_invalid_units_without_losing_the_pair_denominator(self):
        for value in ("[true,0]", "[true]", "[0,false]", "false", "[true,false]解释"):
            self.assertIsNone(decode(value, 2, {"place": "last"}))
        self.assertIs(decode("[true,false]", 2, {"place": "first"}), True)
        self.assertIs(decode("[true,false]", 2, {"place": "last"}), False)
        self.assertEqual(pair([False, False, None], [True, False, True], swap=True),
                         dict(total=3, both_valid=2, bit_changes=1, decision_changes=1))
        self.assertEqual(pair([False], [False], swap=True)["decision_changes"], 1)
