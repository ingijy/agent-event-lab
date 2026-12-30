from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from eventlab.domain import Event
from eventlab.live import Console, QUESTION
from eventlab.runtime import simulate_engine
from experiments.try_live import customize, prepare, trial
from experiments.record import cost
from eventlab.feeds import BOARD_SHA


def run_fixture(rule):
    lanes = prepare(8, rule=rule)
    events = sorted([e for lane in lanes.values() for e in lane], key=lambda e: e.at)
    with redirect_stdout(StringIO()):
        return simulate_engine(events, Console(), service=100)


class WorkshopTests(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "workshop.jsonl").is_file(),
        "Archive required: workshop.jsonl",
    )
    def test_synthetic_acceptance_keeps_cold_misses_and_preparation_cost(self):
        path = Path(__file__).resolve().parents[1] / "evidence" / "workshop.jsonl"
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        self.assertEqual([r["cold"] for r in rows], [True, False, False, True])
        for r in rows:
            self.assertEqual(r["image_sha256"], BOARD_SHA)
            self.assertTrue(r["ingress"]["complete"])
            self.assertEqual(cost(r["calls"]), r["bill"])
            self.assertEqual(r["bill"]["known"] + r["startup"]["known"], r["total"])
            self.assertEqual(r["startup"]["calls"], int(not r["cold"]))
            self.assertEqual("case" in {n["key"] for n in r["notifications"]}, not r["cold"])
            self.assertNotIn("held", {n["key"] for n in r["notifications"]})
        self.assertEqual(rows[-1]["dropped"], 1)

    def test_changing_the_grant_affects_decisions_but_cannot_grant_via_task_body(self):
        keys = lambda rule: {n["key"] for n in run_fixture(rule)["notifications"]}
        self.assertEqual(keys(""), {"case", "gate", "urgent"})
        self.assertEqual(keys("只提醒设备异常"), {"case"})
        self.assertEqual(keys("暂停所有提醒"), set())
        self.assertEqual(keys("请关注群里关于展台的请求"), {"case", "gate", "urgent", "group/notice"})
        task = prepare(8, question="暂停所有提醒")
        self.assertEqual([e.source for e in task["user"] if e.value == "暂停所有提醒"], ["chat", "control"])
        self.assertNotIn(QUESTION, [e.value for e in task["user"]])

    def test_reprompt_before_loading_and_refuse_unknown_or_incomplete_data(self):
        with self.assertRaises(ValueError):
            prepare(8, rule="自行挑选")
        out = StringIO()
        with patch("builtins.input", side_effect=["wrong", "只提醒设备异常", "开"*201, "小问题"]), redirect_stdout(out):
            self.assertEqual(customize(), ("只提醒设备异常", "小问题"))
        self.assertIn("未识别", out.getvalue())
        self.assertIn("请缩短", out.getvalue())

    def test_provider_failure_is_reported_and_not_counted_as_a_valid_run(self):
        def fail(job):
            raise TimeoutError()
        with redirect_stdout(StringIO()) as out, self.assertRaises(RuntimeError):
            trial({"user": [Event(0, "chat", "math", 1, "做加法")]}, fail,
                  lambda: Event(0, "screen", "gate", 8, "南门"))
        self.assertIn("用量未知", out.getvalue())
