"""只在内存中变造判读器测试桩，不生成任何候选实收。"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check


class TestReader(unittest.TestCase):
    def setUp(self):
        self.suite, self.digest = check.load(check.HERE / "inputs.json")
        self.wanted, _ = check.load(check.HERE / "expected.json")
        self.case = self.suite["cases"]["short"]
        self.want = self.wanted["short"]
        rows = [
            ["a", 10, "push", "rec", [10, 4, "分钟"], "测试桩，主录音机剩余 4 分钟（10 ms）"],
            ["b", 100, "answer", "rec", [10, 4, "分钟"], "测试桩，主录音机剩余 4 分钟（10 ms）"],
        ]
        self.run_data = dict(attempted=3, through_ms=800, error=None,
                             sent=rows, received=copy.deepcopy(rows))

    def judge(self):
        return check.compare_case(self.case, self.want, self.run_data)

    def test_reference(self):
        check.validate(self.suite, self.wanted)
        self.assertTrue(self.judge()["符合"])

    def test_accepted_too_late(self):
        self.run_data["received"][1][1] = 510
        r = self.judge()
        self.assertFalse(r["符合"])
        self.assertEqual([r["发出"]["吻合"], r["实收"]["吻合"]], [2, 1])

    def test_no_ack(self):
        self.run_data["received"].pop()
        self.assertFalse(self.judge()["符合"])

    def test_no_send(self):
        self.run_data["sent"].pop()
        self.assertFalse(self.judge()["符合"])

    def test_extra_and_missing_same_count(self):
        for lane in ("sent", "received"):
            self.run_data[lane][1][1:3] = [11, "push"]
        self.assertEqual(self.judge()["实收"], {"条数":2, "吻合":1})

    def test_bad_current_fact(self):
        for index, value in ((2,"preview"), (3,"bat"), (4,[10,4,"%"]),
                             (4,[11,4,"分钟"]), (4,[10,14,"分钟"]), (4,None)):
            with self.subTest(index=index, value=value):
                for lane in ("sent", "received"):
                    self.run_data[lane][1][index] = value
                self.assertFalse(self.judge()["符合"])
                for lane in ("sent", "received"):
                    self.run_data[lane][1][index] = self.want[1][index]

    def test_bad_text_or_order(self):
        for index, value in ((5, "内容截断"), (1,99), (0,"other")):
            with self.subTest(index=index):
                self.run_data["received"][1][index] = value
                self.assertFalse(self.judge()["符合"])
                self.run_data["received"] = copy.deepcopy(self.run_data["sent"])

    def test_incomplete(self):
        for field, value in (("attempted",2), ("through_ms",799), ("error","绑定失败")):
            with self.subTest(field=field):
                before = self.run_data[field]
                self.run_data[field] = value
                self.assertFalse(self.judge()["符合"])
                self.run_data[field] = before

    def test_invalid_types_and_duplicate_id(self):
        for index, value in ((1,True), (4,[10,True,"分钟"]), (0,"a")):
            self.run_data["received"][1][index] = value
            with self.assertRaises(ValueError):
                self.judge()
            self.run_data["received"] = copy.deepcopy(self.run_data["sent"])

    def test_wrong_run_or_absent(self):
        doc = {"candidate":"仅内存测试桩", "input_sha256":"other", "runs":{"short":self.run_data}}
        with self.assertRaises(ValueError):
            check.compare(self.suite, self.digest, self.wanted, doc)
        doc["input_sha256"] = self.digest
        report = check.compare(self.suite, self.digest, self.wanted, doc)
        self.assertEqual(len(report["无记录"]), 9)


if __name__ == "__main__":
    unittest.main()
