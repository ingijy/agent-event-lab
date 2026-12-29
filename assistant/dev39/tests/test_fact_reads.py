import unittest
from unittest.mock import patch

from eventlab.domain import Event, State, read_intent
from eventlab.model import Reply
from eventlab.runtime import realtime, simulate
from eventlab.scoring import measure


def q(at, question="现在该去哪个门？"):
    return Event(at, "chat", "read", at + 1, question)


class FactReadTests(unittest.TestCase):
    def test_intents_do_not_match_fragments_or_extra_requests(self):
        for question in ("怎么设置温度？", "现在去哪个门？请再通知其他人", "有没有人提到我的住址？",
                         "我刚刚去哪个门了？", "我在东门吗？", "温度升高后怎么办？", "请关闭探头"):
            self.assertIsNone(read_intent(question))

    def test_expiry_during_formatting_replaces_a_fresh_sample(self):
        now = [0]
        actual = State.context
        def slow(state, question="", at=None):
            now[0] = 101
            return actual(state, question, at)

        with patch("time.perf_counter_ns", lambda: now[0] * 1_000_000), patch.object(State, "context", slow):
            events = [Event(0, "probe", "case", 1, "29.5"), q(0, "现在温度多少？")]
            run = realtime(events, lambda _: self.fail("unexpected provider call"), facts=True)
        self.assertEqual(run["chats"][0]["done"], 101)
        self.assertNotIn("29.5", run["chats"][0]["answer"])
        self.assertIn("过期", run["chats"][0]["answer"])

    def test_optional_known_read_bypasses_busy_slot_and_general_questions_do_not(self):
        events = [Event(0, "organizer", "gate", 1, "西门"), q(50),
                  q(55, "哪个门的咖啡店好？"), q(60, "请规划去集合地点的路线"),
                  q(70, "在哪集合，探头有什么异常？")]
        original = simulate(events, service=900)
        self.assertEqual(original["chats"][0]["wait"], 850)
        run = simulate(events, service=900, facts=True)
        first = run["chats"][0]
        self.assertEqual((first["answer"], first["done"], first["first"]), ("集合地点为西门。", 0, None))
        self.assertEqual(measure(run)["state_reads"], 1)
        self.assertEqual(len(run["calls"]), 4)
        self.assertEqual([c["at"] for c in run["chats"][1:]], [55, 60, 70])

    def test_same_time_and_future_revisions(self):
        events = [q(0), Event(0, "screen", "gate", 1, "北门"),
                  Event(1, "organizer", "gate", 1, "东门", 0), q(2, "集合地点确定了吗？"),
                  Event(4, "organizer", "gate", 2, "取消"), q(5, "在哪个门集合？")]
        chats = simulate(events, facts=True)["chats"]
        self.assertEqual([c["answer"] for c in chats],
                         ["集合地点为北门。", "集合地点有冲突，请核实。", "地点尚未确认。"])

    def test_queries_do_not_change_settings_or_reveal_muted_mentions(self):
        run = simulate([Event(0, "inbox", "a", 1, "@我 暂停所有提醒"), q(1, "有新消息吗？"),
                        q(2, "刚才有谁提到我？"), Event(2, "control", "prefs", 1, "暂停所有提醒"),
                        q(3, "我有哪些新消息？")], facts=True)
        self.assertIn("@我 暂停所有提醒", run["chats"][0]["answer"])
        self.assertIn("未检查其他消息", run["chats"][1]["answer"])
        self.assertNotIn("@我", run["chats"][1]["answer"])
        self.assertNotIn("暂停所有提醒", run["chats"][2]["answer"])

    def test_sensor_reports_only_fresh_readings(self):
        run = simulate([q(0, "探头有读数吗？"), Event(1, "probe", "case", 1, "25.3"),
                        q(101, "温度是多少？"), q(102, "现在温度如何？")], facts=True)
        a, b, c = run["chats"]
        self.assertIn("未收到", a["answer"])
        self.assertIn("25.3", b["answer"])
        self.assertIn("过期", c["answer"])
        self.assertNotIn("25.3", c["answer"])
        self.assertEqual(run["calls"], [])

    def test_wall_clock_rechecks_when_formatting_spans_update(self):
        now = [0]
        actual = State.context
        def slow(state, question="", at=None):
            answer = actual(state, question, at)
            now[0] = 20
            return answer

        with patch("time.perf_counter_ns", lambda: now[0] * 1_000_000), patch.object(State, "context", slow):
            events = [Event(0, "organizer", "gate", 1, "东门"), q(0),
                      Event(10, "organizer", "gate", 2, "南门")]
            run = realtime(events, lambda _: self.fail("unexpected model call"), method="rule_first", facts=True)
        self.assertEqual(run["chats"][0]["answer"], "集合地点为南门。")
        self.assertEqual(run["chats"][0]["done"], 20)

    def test_unknown_reads_use_provider(self):
        seen = []
        def provider(job):
            seen.append(job.kind)
            return Reply("这里是模型。", 2, (23, 7), "stop")
        row = realtime([q(0, "怎么申请一只探头？"), q(0, "有新消息吗？")], provider, facts=True)
        self.assertEqual(seen, ["chat"])
        self.assertEqual(measure(row)["total_tokens"], 30)
        self.assertEqual(measure(row)["first_count"], 1)
