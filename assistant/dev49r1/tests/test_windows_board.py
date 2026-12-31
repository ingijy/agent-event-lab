"""The real recognizer is optional. Exercise its process boundary without starting it."""
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from eventlab import windows_board as adapter
from eventlab.domain import Event
from eventlab.feeds import BOARD_SHA


def response(code=0, **changes):
    record = dict(language="zh-Hans-CN", sha256=BOARD_SHA, text="O P E N D AY SOUTH GATE REV 08")
    record.update(changes)
    return subprocess.CompletedProcess([], code, stdout=json.dumps(record).encode("utf-8-sig"))


class WindowsBoardTests(unittest.TestCase):
    def setUp(self):
        platform = patch.object(adapter.sys, "platform", "win32")
        platform.start()
        self.addCleanup(platform.stop)
        process = patch.object(adapter.subprocess, "run", return_value=response())
        self.run_ocr = process.start()
        self.addCleanup(process.stop)

    def test_only_packaged_fixture_and_no_external_input(self):
        self.assertEqual(adapter.read_board(), Event(0, "screen", "gate", 8, "南门", issued=0))
        command, = self.run_ocr.call_args.args
        self.assertEqual(Path(command[0]).name, "powershell.exe")
        self.assertEqual(command[1:], ["-NoProfile", "-NonInteractive", "-File", str(adapter.SCRIPT)])
        self.assertEqual(self.run_ocr.call_args.kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(self.run_ocr.call_args.kwargs["timeout"], 20)
        with self.assertRaises(TypeError):
            adapter.read_board("other.png")
        self.run_ocr.assert_called_once()

    def test_returns_observed_text_not_a_cached_answer(self):
        self.run_ocr.return_value = response(text="OPEN DAY W E S T GATE R EV 27")
        self.assertEqual(adapter.read_board(), Event(0, "screen", "gate", 27, "西门", issued=0))

    def test_unavailable_platform_script_or_fixture_fails_before_launch(self):
        with patch.object(adapter.sys, "platform", "linux"), self.assertRaisesRegex(RuntimeError, "Windows"):
            adapter.read_board()
        with patch.object(adapter, "SCRIPT", adapter.PACKAGE / "missing.ps1"):
            with self.assertRaisesRegex(RuntimeError, "脚本"):
                adapter.read_board()
        with patch.object(Path, "read_bytes", return_value=b"changed"), self.assertRaisesRegex(RuntimeError, "摘要"):
            adapter.read_board()
        with patch.object(Path, "read_bytes", side_effect=OSError), self.assertRaisesRegex(RuntimeError, "读取"):
            adapter.read_board()
        self.run_ocr.assert_not_called()

    def test_timeout_and_launch_failure_are_distinct(self):
        self.run_ocr.side_effect = subprocess.TimeoutExpired("powershell.exe", 20)
        with self.assertRaisesRegex(RuntimeError, "超时"):
            adapter.read_board()
        self.run_ocr.side_effect = FileNotFoundError
        with self.assertRaisesRegex(RuntimeError, "启动"):
            adapter.read_board()

    def test_nonzero_exit_overrides_even_a_well_formed_record(self):
        for code, reason in ((1, "退出码 1"), (3, "zh-Hans-CN"), (4, "摘要")):
            self.run_ocr.return_value = response(code)
            with self.subTest(code=code), self.assertRaisesRegex(RuntimeError, reason):
                adapter.read_board()

    def test_missing_ambiguous_or_corrupt_results_never_fall_back(self):
        for payload in (b"", b"\xff", b"{}", b'{"text":"a","text":"b"}',
                        response().stdout * 2, response(language="other").stdout,
                        response(sha256="bad").stdout, response(text=None).stdout,
                        response(text="OPEN DAY S0UTH GATE REV 08").stdout):
            self.run_ocr.return_value = subprocess.CompletedProcess([], 0, stdout=payload)
            with self.subTest(payload=payload), self.assertRaises(RuntimeError):
                adapter.read_board()
