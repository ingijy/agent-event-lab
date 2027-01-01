"""Synthetic user turns through the replay adapter; no model or wall clock."""
import unittest

from eventlab.cli import additional
from eventlab.domain import Event, RULES, parse_rule
from eventlab.runtime import simulate


PAUSE = "先别给我发任何提醒了"
RESUME = "把所有提醒都重新打开吧"


def replay(*turns, other=()):
    events = [*other, Event(1500, "inbox", "duty", 1, "@我 请确认值班安排")]
    events.extend(additional(turns, events))
    return simulate(sorted(events, key=lambda e: e.at), method="hybrid", slots=1, service=350)


class SpokenControlTests(unittest.TestCase):
    def test_only_complete_requests_for_all_reminders(self):
        for text in (
            "要不要暂停所有提醒？", PAUSE + "？", "请问能不能把所有提醒都关掉",
            "“" + PAUSE + "”", "同事说" + PAUSE, "转发：" + RESUME,
            "别给他发任何提醒了", "先别给我发任何会议提醒了", "先别提醒我了",
            "不要关闭所有提醒", "如果开会就" + PAUSE, PAUSE + "，除非有急事",
            "所有提醒已经关闭了", "重新打开全部提醒了吗", "恢复", "不要恢复全部提醒",
            "接下来0秒" + PAUSE, "接下来1000秒" + PAUSE,
        ):
            with self.subTest(text=text):
                self.assertIsNone(parse_rule(text))
                self.assertEqual(len(replay("0:" + text)["notifications"]), 1)
                self.assertFalse(replay("0:暂停所有提醒", "100:" + text)["notifications"])

    def test_only_user_commands_can_change_policy(self):
        for source in ("inbox", "group", "chat"):
            with self.subTest(source=source):
                quote = Event(0, source, "quote", 1, PAUSE)
                self.assertEqual([n["key"] for n in replay(other=[quote])["notifications"]], ["duty"])
                restore = Event(100, source, "quote", 1, RESUME)
                self.assertFalse(replay("0:暂停所有提醒", other=[restore])["notifications"])

    def test_original_commands_and_duration(self):
        for name in RULES:
            with self.subTest(name=name):
                self.assertEqual(parse_rule("请帮我从现在起，接下来2秒，" + name + "！"), (name, 2000))

    def test_natural_pause(self):
        for text in (PAUSE, "请不要再向我发送任何提醒。", "先把所有的提醒都关掉吧", "关闭全部提醒"):
            with self.subTest(text=text):
                result = replay("0:" + text)
                self.assertEqual(result["notifications"], [])
                self.assertEqual(result["chats"], [])

    def test_explicit_resume_all(self):
        for text in (RESUME, "恢复所有提醒", "现在继续给我发全部提醒吧"):
            with self.subTest(text=text):
                result = replay("0:暂停所有提醒", "750:" + text)
                self.assertEqual([n["key"] for n in result["notifications"]], ["duty"])
                self.assertEqual(result["chats"], [])

    def test_interruption_cancels_only_the_pending_alert(self):
        new = Event(2200, "inbox", "later", 1, "@我 请确认换班时间")
        result = replay("1800:" + PAUSE, "1900:" + RESUME, other=[new])
        self.assertEqual([n["key"] for n in result["notifications"]], ["later"])
        self.assertEqual(result["dropped"], 1)

    def test_timed_pause_reverts_to_previous_filter(self):
        updates = [Event(1200, "organizer", "gate", 1, "北门"),
                   Event(2000, "organizer", "gate", 2, "南门"),
                   Event(2001, "inbox", "later", 1, "@我 请确认换班时间")]
        result = replay("0:只提醒地点变更", "1000:接下来1秒，" + PAUSE, other=updates)
        self.assertEqual(parse_rule("接下来1秒，" + PAUSE), ("暂停所有提醒", 1000))
        self.assertEqual([n["display"] for n in result["notifications"]], ["集合地点为南门"])
