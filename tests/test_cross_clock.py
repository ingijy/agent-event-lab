"""Replayed content and charges can be right while latency intervals are impossible."""
from pathlib import Path
import unittest
from unittest.mock import patch

from experiments import analyze_mixed, analyze_reserve
from experiments.report_roles import read


ROOT = Path(__file__).resolve().parents[1]


def analyze_changed(name, edit):
    path = ROOT / "evidence" / (name + "-public-8b.jsonl")
    rows, sha = read(path)
    row = next(x for x in rows if x["kind"] == "trial" and x["arm"] == "local" and x["dataset"] == "example")
    edit(row)
    module = analyze_reserve if name == "reserve" else analyze_mixed
    kwargs = {"codec": name == "codec"} if name != "reserve" else {}
    with patch.object(module, "read", return_value=(rows, sha)):
        module.analyze(path, ROOT, **kwargs)


class CrossClockTests(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "codec-public-8b.jsonl").is_file() and (Path(__file__).resolve().parents[1] / "evidence" / "mixed-public-8b.jsonl").is_file() and (Path(__file__).resolve().parents[1] / "evidence" / "reserve-public-8b.jsonl").is_file(),
        "Archive required: codec-public-8b.jsonl, mixed-public-8b.jsonl, reserve-public-8b.jsonl",
    )
    def test_nonzero_meter_duration_cannot_fit_in_a_zero_length_slot(self):
        def shrink(row):
            c = next(c for c in row["run"]["calls"] if c["kind"] == "event")
            self.assertGreater(c["end"] - c["start"], 5)
            c["start"] = c["end"]
        for name in ("mixed", "codec", "reserve"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                analyze_changed(name, shrink)

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "codec-public-8b.jsonl").is_file(),
        "Archive required: codec-public-8b.jsonl",
    )
    def test_one_origin_per_trial_even_if_all_individual_durations_match(self):
        def jump(row):
            a = row["attempts"][0]
            for k in ("start_ms", "end_ms"):
                a[k] += 20
            self.assertLess(a["end_ms"], row["elapsed_ms"])
        with self.assertRaises(ValueError):
            analyze_changed("codec", jump)

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "mixed-public-8b.jsonl").is_file(),
        "Archive required: mixed-public-8b.jsonl",
    )
    def test_first_token_and_trial_end_must_not_contradict_attempts(self):
        for name, value in (("first_ms", 100000), ("first_ms", -1), ("elapsed_ms", 1)):
            def mutate(row):
                if name == "elapsed_ms":
                    row[name] = value
                else:
                    row["attempts"][0][name] = value
            with self.subTest(change=(name, value)), self.assertRaises(ValueError):
                analyze_changed("mixed", mutate)
