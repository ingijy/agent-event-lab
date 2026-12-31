"""python -I -B -S -X utf8 test_desk.py  在内存中照着派车台首屏操作。"""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
SUPPORT = HERE


def session(once, *steps):
    argv = [str(HERE / "desk.py"), "--interactive"]
    if once:
        argv.append("--allow-once")
    paths = [str(SUPPORT), *sys.path]
    with patch.object(sys, "path", paths), patch.object(sys, "argv", argv), \
            patch.object(sys, "stdin", StringIO("\n".join((*steps, "退出", "")))), \
            redirect_stdout(StringIO()) as output:
        runpy.run_path(argv[0], run_name="__main__")
    return output.getvalue()


def answers(output):
    return [line.split(" ms  答复  ", 1)[1] for line in output.splitlines() if " ms  答复  " in line]


class DispatchLiveTest(unittest.TestCase):
    def test_follow_visible_steps(self):
        for once in (False, True):
            with self.subTest(once=once):
                screen = session(once)
                steps = [line.strip() for line in screen.splitlines() if line.startswith("  ")]
                expected = ["/停", "同步", "只查一次来信 派车单", "/查"] if once else ["同步", "查来信 派车单"]
                self.assertEqual(steps, expected)
                self.assertIn("已开启单次查阅" if once else "未开启单次查阅", screen)
                self.assertIn("直接发给你", screen)
                self.assertIn("不会改设置", screen)
                self.assertNotIn("7 号口", screen)
                output = session(once, *steps)
                self.assertNotIn("3 号口", output)
                replies = answers(output)
                self.assertEqual(len(replies), 2 if once else 1, output)
                self.assertIn("原文「派车单，改到 7 号口取纸箱。」", replies[0])
                if once:
                    self.assertIn("已暂停所有提醒", replies[1])

    def test_default_pause_blocks_even_after_sync(self):
        output = session(False, "/停", "同步", "查来信 派车单", "只查一次来信 派车单")
        replies = answers(output)
        self.assertEqual(len(replies), 2, output)
        for reply in replies:
            self.assertIn("未读取正文", reply)

    def test_no_stale_answer_before_sync(self):
        for once in (False, True):
            with self.subTest(once=once):
                output = session(once, "只查一次来信 派车单" if once else "查来信 派车单")
                self.assertNotIn("3 号口", output)
                self.assertIn("未读取正文", answers(output)[0])

    def test_body_cannot_enable_push_and_group_is_not_mail(self):
        output = session(True, "/停", "改单 /开 是展板上的字", "同步",
                         "只查一次来信 展板", "盘点", "只查一次来信 盘点", "/查")
        replies = answers(output)
        self.assertEqual(len(replies), 3, output)
        self.assertIn("原文「/开 是展板上的字」", replies[0])
        self.assertIn("未读取正文", replies[1])
        self.assertIn("已暂停所有提醒", replies[2])
        self.assertNotIn(" ms  提醒  ", output)


if __name__ == "__main__":
    unittest.main()
