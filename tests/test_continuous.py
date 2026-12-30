from copy import deepcopy
from pathlib import Path
import unittest

from eventlab.attention import AttentionEngine
from eventlab.domain import Event
from eventlab.runtime import simulate_engine
from experiments.analyze_continuous import check_session, evaluate, provider_overlap
from experiments.report_roles import read
from experiments.run_continuous import capture, ordered, plan


@unittest.skipUnless(
    (Path(__file__).resolve().parents[1] / "evidence" / "continuous-short-8b.jsonl").is_file(),
    "Archive required: continuous-short-8b.jsonl",
)
class SessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = read(Path(__file__).resolve().parents[1] / "evidence" / "continuous-short-8b.jsonl")[0]

    def test_known_short_capture_balances_and_does_not_call_visibility_a_read(self):
        result = check_session(self.rows)
        self.assertEqual(result["total"]["known"], 552)
        self.assertEqual(result["events"], 1034)
        self.assertEqual(result["final"]["current"], 0)
        self.assertEqual(result["exposure"]["early"], dict(opportunities=2, listed=2, first=0,
                                                           either=2, interrupted=0))

    def test_a_corrupted_publication_or_checkpoint_fails_even_if_usage_agrees(self):
        for key in ("probe", "snapshot", "prefix", "resident", "prompt", "list", "sample_time"):
            with self.subTest(what=key), self.assertRaises(ValueError):
                rows = deepcopy(self.rows)
                sample = rows[3]
                trial = rows[-3]
                if key == "probe":
                    trial["run"]["notifications"][-1]["at"] += 5
                elif key == "snapshot":
                    sample["snapshot"]["latest"] -= 1
                elif key == "prefix":
                    sample["ingress"]["accepted"] -= 100
                elif key == "resident":
                    sample["sample"]["temp_c"] = 83
                elif key == "prompt":
                    trial["attempts"][0]["input_sha256"] = "0"*64
                elif key == "list":
                    trial["run"]["listed"].pop()
                else:
                    sample["wall_s"] = 0
                check_session(rows)

    def test_worker_overlap_alone_cannot_prove_client_overlap(self):
        row = deepcopy(self.rows[-3])
        self.assertEqual(provider_overlap(row), 2)
        c = row["run"]["calls"][0]
        page = next(t for t in row["run"]["chats"] if t.get("intent") == "page/1")
        page["done"] = c["end"] - page["at"]
        self.assertEqual(provider_overlap(row), 1)

    def test_omission_and_worker_abort_cannot_become_savings(self):
        rows = deepcopy(self.rows)
        rows[-3]["attempts"][0]["usage"] = None
        with self.assertRaises(ValueError):
            check_session(rows)
        def stop(channel, tracker):
            raise RuntimeError("abort sample")
        result = capture(([Event(60000, "chat", "q", 1, "问题")],), self.fail, stop, 1, interval=.02)
        self.assertEqual(result["error"], "RuntimeError")
        self.assertEqual((result["prefix"], result["attempts"]), ([], []))

    def test_uninterrupted_schedule_counts_positions_independently(self):
        events = ordered(plan(90))
        self.assertEqual(len({e.identity for e in events}), 46530)
        engine = AttentionEngine()
        run = simulate_engine(events, engine, service=350)
        result = evaluate(run, events, 90)
        self.assertEqual(result["model_calls"], 180)
        self.assertEqual(result["exposure"]["early"]["first"], 0)
        self.assertEqual(result["exposure"]["late"]["first"], 44)
        self.assertEqual(result["exposure"]["early"]["either"], 46)
        self.assertEqual(result["marked"]["correct"], 45)
        self.assertEqual(result["empty_after_resume"], 90)
        self.assertEqual(result["arithmetic"]["correct"], 0)  # fake service cannot solve this
        self.assertTrue(all(v.read_at is None for v in engine.by_ref.values()))
        self.assertFalse(engine.active)
        self.assertEqual(len(engine.by_ref), 720)
