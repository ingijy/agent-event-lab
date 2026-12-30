"""Predeclared role-review protocol and fair controls on public toy data."""
import json
import unittest

from eventlab.domain import Event
from eventlab.model import Reply
from eventlab.triage import ReviewEngine, feed, METHODS


def message(i, text="物流进度"):
    return Event(i * 30, "group", f"m-{i}", 1, text)


class ReviewTests(unittest.TestCase):
    def test_vote_is_total_and_uses_keys_not_field_order(self):
        engine = ReviewEngine("ready", "物流", protocol="vote")
        engine.arrive(message(0))
        engine.arrive(message(1))
        job = engine.take(70)
        self.assertEqual(job.response_schema()["required"], ["1", "2"])
        self.assertEqual(job.select('{"2":"是","1":"否"}'), [job.cards[1]])
        for bad in ('{"1":"是"}', '{"1":"是","2":"否","2":"是"}',
                    '{"1":true,"2":false}', '{"2":"是","3":"否"}', '[]'):
            with self.assertRaises(ValueError):
                job.select(bad)

    def test_no_future_or_answer_in_review(self):
        engine = ReviewEngine("ready", "物流")
        engine.arrive(message(0, "请物流负责人安排车辆"))
        job = engine.take(0)
        encoded = json.dumps(job.messages(), ensure_ascii=False)
        self.assertIn("请物流负责人安排车辆", encoded)
        self.assertIn("物流", encoded)
        self.assertNotIn("m-0", encoded)
        self.assertNotIn("expected", encoded)
        self.assertNotIn("true_label", encoded)
        engine.arrive(message(1, "任务取消"))
        self.assertEqual(encoded, json.dumps(job.messages(), ensure_ascii=False))

    def test_equal_full_coverage_with_three_different_schedules(self):
        for method, expected in [("each", [1] * 10), ("window", [8, 2]), ("ready", [8, 2])]:
            engine = ReviewEngine(method, "物流")
            for i in range(10):
                engine.arrive(message(i))
            engine.flush(500)
            jobs = []
            while engine.pending:
                jobs.append(engine.take(500))
            self.assertEqual([len(j.events) for j in jobs], expected)
            self.assertEqual([e.key for j in jobs for e in j.events], [f"m-{i}" for i in range(10)])
            self.assertEqual(engine.out["unstarted_peak"], 10)
            self.assertEqual(engine.unstarted, 0)

    def test_immediate_when_idle_and_fill_on_backlog(self):
        engine = ReviewEngine("ready", "物流")
        engine.arrive(message(0))
        self.assertEqual(len(engine.take(0).events), 1)
        for i in range(1, 5):
            engine.arrive(message(i))
        engine.arrive(Event(200, "chat", "q", 1, "去哪个门？"))
        self.assertEqual(engine.take(240).kind, "chat")
        self.assertEqual(len(engine.take(250).events), 4)

    def test_window_has_a_fixed_deadline(self):
        engine = ReviewEngine("window", "物流")
        engine.arrive(message(0))
        engine.arrive(message(7))
        self.assertEqual(engine.timer(), 240)
        engine.flush(239)
        self.assertIsNone(engine.take(239))
        engine.flush(240)
        self.assertEqual(len(engine.take(240).events), 2)

    def test_reviewer_can_recover_indirect_request_not_admitted_by_rule(self):
        missed = message(0, "负责物流的同学，今晚派一辆车吧")
        for name in METHODS:
            engine = ReviewEngine(name, "物流")
            engine.arrive(missed)
            engine.flush(300)
            job = engine.take(300)
            if name == "screen":
                self.assertIsNone(job)
                continue
            engine.finish(job, 300, 360, Reply('{"show":[1]}', 30, (100, 5)))
            self.assertEqual(engine.out["notifications"][0]["display"], missed.value)

    def test_invalid_decisions_and_stale_work_cannot_publish(self):
        for value in ('{"show":[1]}', '{"show":[1,1]}', '{"show":[-1]}', '{}'):
            engine = ReviewEngine("ready", "物流")
            engine.arrive(message(0, "@我 请叫车"))
            job = engine.take(0)
            engine.arrive(Event(10, "group", "m-0", 2, "已经取消"))
            engine.finish(job, 0, 50, Reply(value, 12, (39, 2)))
            self.assertFalse(engine.out["notifications"])
            self.assertEqual(engine.out["calls"][0]["usage"], (39, 2))

    def test_different_keys_same_text_not_merged(self):
        engine = ReviewEngine("ready", "物流")
        engine.arrive(message(0))
        engine.arrive(message(1))
        job = engine.take(40)
        engine.finish(job, 40, 60, Reply('{"show":[2,1]}'))
        self.assertEqual({n["key"] for n in engine.out["notifications"]}, {"group/m-0", "group/m-1"})

    def test_roles_are_not_embedded_in_stream_or_case_ids(self):
        rows = feed(["物流进度"] * 24)
        self.assertEqual([e.at for e in rows if e.source == "chat"], [190, 590])
        self.assertEqual(len([e for e in rows if e.source == "group"]), 24)
        with self.assertRaises(ValueError):
            feed(["太长" * 1000])
