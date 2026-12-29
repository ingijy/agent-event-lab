"""Tests for the installed workshop entry, using no service or real inbox."""
import contextlib
import io
import unittest
from unittest.mock import patch

from eventlab.domain import Event
from eventlab.live import main, send_image


class LiveCommandTests(unittest.TestCase):
    def command(self, *args):
        out = io.StringIO()
        with patch("sys.argv", ["eventlab-live", *args]), contextlib.redirect_stdout(out):
            main()
        return out.getvalue()

    def test_replay_cannot_import_other_writers(self):
        for flag in ("--interactive", "--windows-ocr", "--burst", "--feed"):
            with self.subTest(flag=flag), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as caught:
                tail = {"--burst": ["8"], "--feed": ["group", "input"]}.get(flag, [])
                self.command("--replay", "file", flag, *tail)
            self.assertEqual(caught.exception.code, 2)

    def test_cancelled_replay_and_held_mail_do_not_leak(self):
        items = [
            Event(0, "organizer", "gate", 1, "东门"),
            Event(0, "chat", "q", 1, "我们在哪个门集合？"),
            Event(0, "organizer", "gate", 2, "取消"),
            Event(0, "control", "prefs", 1, "先别给我发任何提醒了"),
            Event(0, "inbox", "x", 1, "@我 领卡在签到台"),
            Event(0, "chat", "q", 2, "现在的提醒设置是什么？"),
        ]
        with patch("eventlab.sources.load_replay", return_value=items) as load, \
                patch("eventlab.live.play", side_effect=AssertionError):
            out = self.command("--method", "rule_first", "--slots", "2", "--replay", "local.jsonl")
        load.assert_called_once_with("local.jsonl")
        self.assertIn("已取消", out)
        self.assertIn("已暂停", out)
        self.assertNotIn("东门", out)
        self.assertNotIn("签到台", out)
        self.assertIn("接收 6 拒收 0", out)
        self.assertIn("rule_first", out)

    def test_actual_failure_visible_to_foreground_without_fallback(self):
        out = io.StringIO()
        def broken():
            raise RuntimeError("缺少组件")
        with contextlib.redirect_stdout(out), self.assertRaisesRegex(RuntimeError, "缺少组件"):
            send_image(None, broken)
        self.assertIn("本轮不完整", out.getvalue())
