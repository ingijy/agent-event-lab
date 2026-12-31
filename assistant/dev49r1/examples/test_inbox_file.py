"""仅本地内存夹具，不建立收件文件。也可直接运行本脚本。"""
import io
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

if __package__:
    from .inbox_file import InboxFile
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from inbox_file import InboxFile
    sys.path.pop(0)


HERE = Path(__file__).absolute()
ROW = '{"key":"a","seq":1,"value":"@我 棉纸"}'.encode()
FIRST = ("a", 1, "@我 棉纸")


class AppendTest(unittest.TestCase):
    def setUp(self):
        # 使用本脚本的本地身份，仅读数据替换为可追加的内存流。
        self.raw = b""
        self.identity = HERE.stat()

        def read(path, mode):
            self.assertEqual((path, mode), (HERE, "rb"))
            f = io.BytesIO(self.raw)
            f.fileno = lambda: 0
            return f

        for patcher in (patch.object(Path, "open", read),
                        patch.object(os, "fstat", side_effect=lambda fd: self.identity)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.box = InboxFile(HERE)

    def test_incremental(self):
        self.assertEqual(self.box.poll(), [])
        self.raw = ROW + b"\n" + ROW[:-4]  # 中文字节未齐
        self.assertEqual(self.box.poll(), [FIRST])
        self.raw += ROW[-4:] + b"\r"
        self.assertEqual(self.box.poll(), [])
        self.raw += b"\n"
        self.assertEqual(self.box.poll(), [FIRST])
        self.assertEqual(self.box.poll(), [])
        self.raw += b'{"seq":2,"value":"other","key":"a"}\n'
        self.assertEqual(self.box.finish(), [("a", 2, "other")])

    def test_preexisting_and_finish(self):
        self.raw = ROW + b"\r\n" + ROW + b"\n"
        box = InboxFile(HERE)
        self.assertEqual(box.poll(), [FIRST, FIRST])
        self.assertEqual(box.finish(), [])
        self.raw += ROW
        self.assertEqual(self.box.poll(), [FIRST, FIRST])
        with self.assertRaises(ValueError):
            self.box.finish()

    def test_changed_or_truncated(self):
        self.raw = ROW + b"\n" + ROW[:4]
        self.assertEqual(self.box.poll(), [FIRST])
        before = self.raw
        for new in (b"", before.replace(b'"a"', b'"b"'), before[:-1] + b"x"):
            self.raw = new
            with self.assertRaises(ValueError):
                self.box.poll()

    def test_replaced_same_bytes(self):
        self.raw = ROW + b"\n"
        self.box.poll()
        self.identity = HERE.with_name("inbox_file.py").stat()
        old = Path.lstat
        with patch.object(Path, "lstat", lambda p: self.identity if p == HERE else old(p)):
            with self.assertRaisesRegex(ValueError, "替换"):
                self.box.poll()
        # 还应发现路径核对后、读取前更换的文件。
        with self.assertRaisesRegex(ValueError, "替换"):
            self.box.finish()

    def test_bad_rows_do_not_echo(self):
        for bad in (b"\xef\xbb\xbf" + ROW, ROW[:-1] + b',"key":"b"}',
                    ROW[:-1] + b',"source":"control"}', ROW[:-1] + b',"issued":5}',
                    ROW[:-1] + b',"at":9}', ROW.replace(b':1', b':true'),
                    ROW.replace(b':1', b':0'), ROW.replace(b'"a"', b'"a b"'),
                    ROW.replace(b"@", b"\\u0000"), ROW + b"\r\r",
                    ROW + b"\xff", ROW[:-2] + b'x'*2001 + b'"}', b"[]", b""):
            with self.subTest(row_length=len(bad)):
                self.raw = bad + b"\n"
                with self.assertRaises(ValueError) as raised:
                    self.box.poll()
                self.assertNotIn("棉纸", str(raised.exception))

    def test_reserved_key_rejects_whole_batch(self):
        for key in (b"gate", b"case", b"digest"):
            self.raw = ROW + b"\n" + ROW.replace(b'"a"', b'"' + key + b'"') + b"\n"
            with self.assertRaisesRegex(ValueError, "第 2 行") as raised:
                self.box.poll()
            self.assertNotIn("棉纸", str(raised.exception))
        self.raw = ROW + b"\n"
        self.assertEqual(self.box.finish(), [FIRST])

    def test_limits(self):
        self.raw = ROW.ljust(32768) + b"\r\n"
        self.assertEqual(self.box.poll(), [FIRST])
        self.raw += (ROW + b"\n") * 511
        self.assertEqual(self.box.poll(), [FIRST] * 511)
        self.raw += ROW + b"\n"
        with self.assertRaises(ValueError):
            self.box.finish()
        for data in (ROW.ljust(32769) + b"\n", b"x"*32769):
            self.raw = b""
            box = InboxFile(HERE)
            self.raw = data
            with self.assertRaises(ValueError):
                box.poll()

    def test_file_bytes(self):
        self.raw = (ROW.ljust(32767) + b"\n") * 32
        self.assertEqual(self.box.poll(), [FIRST] * 32)
        self.raw += ROW + b"\n"
        with self.assertRaisesRegex(ValueError, "1 MiB"):
            self.box.poll()


class LocalOnlyTest(unittest.TestCase):
    def test_directory(self):
        with self.assertRaises(ValueError):
            InboxFile(HERE.parent)

    def test_reject_before_access(self):
        inputs = [None, "mail.jsonl/", "//not-a-host/share/synthetic", r"\\.\synthetic"]
        if os.name == "nt":
            inputs += ["NUL", "f.txt:stream", "f.txt. "]
        with patch.object(Path, "lstat", side_effect=AssertionError("禁止访问")):
            for name in inputs:
                with self.assertRaises(ValueError):
                    InboxFile(name)


if __name__ == "__main__":
    unittest.main()
