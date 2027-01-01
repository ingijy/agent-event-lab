"""Exercise the actual keyboard parser and pipe decoding, without a model or a live session."""
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
import io
import os
import unittest
from unittest.mock import patch

from eventlab.live import console_input


BOM = "\ufeff"
STOP = ("control", "暂停所有提醒")
START = ("control", "恢复全部提醒")
CHECK = ("chat", "现在的提醒设置是什么？")


def keyboard(lines, *, demo, tty=False, encoding="utf-8"):
    """Use a real local pipe. Simulate TTY status and optionally hide its encoding."""
    codec = encoding or "utf-8"
    data = ("\r\n".join((*lines, "退出", "/开")) + "\r\n").encode(codec)
    if len(data) > 512:
        raise ValueError("Keep the fixture within one small synchronous pipe write")
    rows, output = [], io.StringIO()

    class Channel:
        def post(self, source, key, seq, value):
            rows.append((source, value))

    class Input(io.TextIOWrapper):
        def isatty(self):
            return tty

        @property
        def encoding(self):
            return super().encoding if encoding is not None else None

    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, "rb") as raw:
        with os.fdopen(write_fd, "wb") as writer:
            writer.write(data)
        with Input(raw, encoding=codec, newline=None) as stream, \
                patch("sys.stdin", stream), redirect_stdout(output), redirect_stderr(output):
            console_input(Channel(), demo=demo)
    return rows, Counter(line.strip() for line in output.getvalue().splitlines() if line.strip())


class KeyboardBomTests(unittest.TestCase):
    def rejected(self, bad, *, prefix=(), before=(), **kwargs):
        # Subtract the identical welcome text and any notice for a valid first-line header.
        clean, baseline = keyboard((*prefix, "/停", "/查"), **kwargs)
        expected = [*before, STOP, CHECK]
        self.assertEqual(clean, expected)
        rows, notices = keyboard((*prefix, bad, "/停", "/查"), **kwargs)
        self.assertEqual(rows, expected, "A rejected line must not be posted on any channel")
        extra = "\n".join((notices - baseline).elements())
        self.assertRegex(extra, r"未|没有|拒|忽略|跳过|无效|不[能可接支执处理]|重[输新试]|再.*输",
                         "Give the user a rejection or retry notice for the marked line")

    def test_plain_commands_and_exit(self):
        for demo in (False, True):
            for tty in (False, True):
                with self.subTest(demo=demo, tty=tty):
                    rows, _ = keyboard(("/停", "/查", "/开"), demo=demo, tty=tty)
                    self.assertEqual(rows, [STOP, CHECK, START])

    def test_only_one_utf8_header_then_normal_routing(self):
        quoted = "同事说“暂停所有提醒”。"
        for demo in (False, True):
            for text, first in (("暂停所有提醒", STOP), ("/停", STOP), ("/查", CHECK),
                                (quoted, ("chat", quoted))):
                with self.subTest(demo=demo, text=text):
                    rows, _ = keyboard((BOM + text, "/查"), demo=demo)
                    self.assertEqual(rows, [first, CHECK])
            with self.subTest(demo=demo, source=True):
                rows, _ = keyboard((BOM + "来信 @我 样张", "/查"), demo=demo)
                self.assertEqual(rows, [("inbox", "@我 样张"), CHECK] if demo else [CHECK])

    def test_empty_or_header_only_first_line_spends_the_header(self):
        for demo in (False, True):
            for first in ("", " \t ", BOM, BOM + "   "):
                with self.subTest(demo=demo, first=first):
                    self.rejected(BOM + "/开", prefix=(first,), demo=demo)

    def test_later_header_cannot_resume_or_end_the_session(self):
        for demo in (False, True):
            for bad in (BOM + "恢复全部提醒", BOM + "/开", BOM + "退出"):
                with self.subTest(demo=demo, bad=bad):
                    self.rejected(bad, prefix=("/停",), before=(STOP,), demo=demo)

    def test_space_double_embedded_and_trailing_marks(self):
        for demo in (False, True):
            for bad in (" " + BOM + "/开", "\t" + BOM + "暂停所有提醒", BOM * 2 + "/开",
                        BOM + "/开" + BOM, "暂停" + BOM + "所有提醒", "/" + BOM + "停",
                        "恢复全部提醒" + BOM, "普通" + BOM + "问题"):
                with self.subTest(demo=demo, bad=bad):
                    self.rejected(bad, demo=demo)

    def test_marked_payload_does_not_reach_a_demo_source(self):
        for demo in (False, True):
            for bad in ("来信 @我 样" + BOM + "张", "公告 西门" + BOM, "群聊 " + BOM + "请确认"):
                with self.subTest(demo=demo, bad=bad):
                    self.rejected(bad, demo=demo)

    def test_keyboard_paste_or_non_utf8_is_not_a_header(self):
        for demo in (False, True):
            with self.subTest(demo=demo, encoding=None):
                self.rejected(BOM + "/停", demo=demo, encoding=None)
            for tty, encoding in ((True, "utf-8"), (False, "utf-16-le")):
                for text in ("/开", "暂停所有提醒"):
                    with self.subTest(demo=demo, tty=tty, encoding=encoding, text=text):
                        self.rejected(BOM + text, demo=demo, tty=tty, encoding=encoding)


if __name__ == "__main__":
    unittest.main()
