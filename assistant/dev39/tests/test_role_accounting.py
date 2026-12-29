"""Mutation controls for the offline paired scorer, no external model."""
from copy import deepcopy
import unittest

from eventlab.model import Reply, StreamError
from eventlab.triage import feed, ReviewEngine
from experiments.analyze_roles import agreement, audit, counts, section, targets
from experiments.record import Meter, cost
from experiments.run_roles import trial


def identical(job):
    if job.kind == "chat":
        return Reply("集合地点为东门。", 1, (12, 5), "stop")
    return Reply('{"show":[1]}', 1, (14, 7), "stop")


class RoleAccountingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.texts = ["供水维护负责人请检查水表", "只是进度更新"]
        cls.row = dict(trial(cls.texts, "供水维护", "each", identical, 1), case=0, repeat=0)

    def test_validate_source_and_dispatched_answer(self):
        audit(self.row, self.texts, "供水维护", 30, 1)
        self.assertEqual(len(self.row["attempts"]), 4)
        for mutate in [
            lambda r: r["attempts"].pop(),
            lambda r: r["alerts"].pop(),
            lambda r: r["alerts"][0].update(display="被篡改"),
            lambda r: r["receipts"][0].update(usage=[999, 9]),
            lambda r: r["attempts"][0].update(input_sha256="unrelated"),
            lambda r: r.update(peak_client=2),
            lambda r: r.update(error="TimeoutError"),
            lambda r: r["attempts"][0].update(start_ms=-1),
        ]:
            row = deepcopy(self.row)
            mutate(row)
            with self.assertRaises(ValueError):
                audit(row, self.texts, "供水维护", 30, 1)

    def test_role_pair_requires_both_sides(self):
        ground = [{0, 1}, {0, 2}]
        self.assertEqual(agreement(ground, {(0, 0, 1), (0, 0, 2), (0, 1, 2)}, 1),
                         {"contrast_pairs": 2, "correct_both": 1})
        self.assertIsNone(counts(set(), set(), set())["false_share"])
        for pair in [[[1, 1], []], [[True], []], [[0], []], [[], [3]]]:
            with self.assertRaises(ValueError):
                targets(self.texts, [{"need": need} for need in pair])

    def test_total_includes_chats_and_missing_usage_vetoes_savings(self):
        row = deepcopy(self.row)
        result = section([row], [dict(messages=self.texts)], [{0}, {0}], 1, 30)
        self.assertEqual((result["tp"], result["fn"], result["fp"]), (1, 0, 1))
        self.assertEqual(result["known"], 2 * (14 + 7) + 2 * (12 + 5))
        self.assertEqual(result["chat_known"], 34)
        self.assertTrue(result["valid_for_ratio"])
        row["attempts"][0]["usage"] = None
        self.assertFalse(section([row], [dict(messages=self.texts)], [{0}, {0}], 1, 30)["valid_for_ratio"])

    def test_even_failed_calls_keep_known_usage(self):
        def fail(_):
            raise StreamError("missing terminator", (31, 4))
        meter = Meter(fail)
        engine = ReviewEngine("each", "物流")
        engine.arrive(feed(["请核对"])[0])
        with self.assertRaises(RuntimeError):
            meter(engine.take(0))
        bill = cost(meter.calls)
        self.assertEqual((bill["known"], bill["failed"], meter.active), (35, 1, 0))
