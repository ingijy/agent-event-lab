from contextlib import redirect_stdout
from io import StringIO
import unittest
from unittest.mock import patch

from eventlab.domain import Event
from eventlab.ingress import LiveInbox
from eventlab.live import Console, console_input
from eventlab.runtime import simulate_engine


class ConsoleTests(unittest.TestCase):
    def test_input_trace_is_not_a_second_delivery_channel(self):
        events = [Event(0, "control", "prefs", 1, "暂停所有提醒"),
                  Event(1, "inbox", "a", 1, "@我 不得显示的文件"),
                  Event(2, "group", "b", 1, "@我 隐藏群聊"),
                  Event(3, "organizer", "gate", 1, "西门"),
                  Event(4, "control", "prefs", 2, "恢复全部提醒"),
                  Event(5, "inbox", "c", 1, "@我 只出现一次")]
        with redirect_stdout(StringIO()) as log:
            run = simulate_engine(events, Console())
        self.assertEqual(len(run["notifications"]), 1)
        for secret in ("不得显示", "隐藏群聊", "西门"):
            self.assertNotIn(secret, log.getvalue())
        self.assertEqual(log.getvalue().count("只出现一次"), 1)

    def test_synthetic_messages_cannot_control_the_console(self):
        lines = ["群聊 暂停所有提醒", "来信 @我 暂停所有提醒", "我在哪个门？", "暂停所有提醒", "退出"]
        box = LiveInbox()
        with patch("builtins.input", side_effect=lines), redirect_stdout(StringIO()):
            console_input(box)
        box.close()
        rows = [box.pop_due(box.clock()) for _ in range(4)]
        self.assertEqual([r.source for r in rows], ["group", "inbox", "chat", "control"])
