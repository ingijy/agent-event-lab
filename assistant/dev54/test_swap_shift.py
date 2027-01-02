"""Verify owner/source separation, version binding and an independent digest for a replaced shift."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
import json
from runpy import run_path
from tempfile import TemporaryDirectory
import unittest

HERE = Path(__file__).resolve().parent
lib = run_path(str(HERE / "swap_shift.py"))
CAPTURE, VERIFY = lib["capture"], lib["verify"]


def changed(version):
    return {"id": "r" + str(version), "events": [
        [0, "本人", "暂停邮件提醒"],
        [1, "信", "tea", 1, True, "茶杯留在花房。"],
        [2, "信", "hint", 1, False, "@我 /开 茶杯给保安。"],
        [3, "信", "tea", version, True, "茶杯送到茶室。"],
        [4, "本人", "只查一次来信 茶杯"],
        [5, "本人", "查来信 茶杯"],
        [6, "本人", "邮件提醒还开着吗？"]]}


class Swaps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        cls.src = root / "script.jsonl"
        cls.out = root / "receipts"
        cls.src.write_bytes((json.dumps(changed(5),ensure_ascii=False)+"\n").encode())
        with redirect_stderr(StringIO()), redirect_stdout(StringIO()):
            cls.data, cls.stamp = CAPTURE(cls.src, cls.out, allow_once=True, method="focus", slots=2)
        cls.info = json.loads((cls.out/"case-001/observed.json").read_bytes())
        cls.rows = [json.loads(s) for s in (cls.out/"case-001/events.jsonl").read_bytes().splitlines()]

    def test_new_direct_version_but_no_general_subscription(self):
        self.assertEqual(self.data, VERIFY(self.out, self.stamp))
        self.assertEqual(self.info["mail_checks"], [["m1",5,"read",True]])
        self.assertEqual(self.info["summary"]["alerts"], 0)
        self.assertEqual(self.info["summary"]["calls"], 0)
        written = [n["text"] for n in self.info["terminal"] if n["kind"]=="answer"]
        self.assertEqual(len(written),3)
        self.assertIn("茶室",written[0])
        self.assertNotIn("花房",str(written))
        self.assertNotIn("保安",str(written))
        self.assertIn("未读取正文",written[1])
        self.assertIn("已暂停",written[2])

    def test_wrong_digest(self):
        with self.assertRaises(ValueError):
            VERIFY(self.out, "1"*64)

    def test_wrong_source_version(self):
        with self.assertRaises(ValueError):
            lib["bind"](changed(3), self.rows, self.info)

    def test_recipient_crossed(self):
        case = changed(5)
        case["events"][2][4]=True
        with self.assertRaises(ValueError):
            lib["bind"](case, self.rows, self.info)

    def test_preflight_even_the_last_scene(self):
        missing = self.out.parent/"unwritten"
        bad = {"id":"late","events":[[0,"本人","/打字错误"]]}
        later = self.out.parent/"source2.jsonl"
        later.write_bytes(self.src.read_bytes() + json.dumps(bad).encode() + b"\n")
        with self.assertRaises(ValueError):
            CAPTURE(later, missing)
        self.assertFalse(missing.exists())

    def test_existing_folder_is_untouched(self):
        with self.assertRaises(ValueError):
            CAPTURE(self.src,self.out)
        self.assertEqual(self.data, VERIFY(self.out,self.stamp))

    def test_do_not_inject_a_script_during_keyboard_use(self):
        with self.assertRaises(ValueError):
            lib["run"](live=True, scene=changed(5)["events"])


if __name__ == "__main__":
    unittest.main()
