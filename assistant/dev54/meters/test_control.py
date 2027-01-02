"""内存构造协议反例。可选位置参数为随包 meters 目录，只读其公开开发数据。"""
import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check

SAMPLES = HERE


def fixture():
    # Input 2 is rejected. Input 3 is therefore the *second* admitted item.
    events = [[0, "open", "roll", 1], [5, "sample", "roll", 1, 1, 5, -1],
              [10, "ask", "只关注设备 卷纸机"], [20, "sample", "roll", 1, 2, 20, 9],
              [30, "ask", "查设备 卷纸机"], [70, "ask", "改为关注设备 墨盒"]]
    bindings = {k: dict(name=n, field="余量", unit="米", max=100, low=2, ttl_ms=100)
                for k, n in (("roll", "卷纸机"), ("ink", "墨盒"))}
    suite = {"format": "device-sample/1", "bindings": bindings,
             "cases": {"demo": {"events": events, "end_ms": 100}}}
    expected = {"demo": [[10, 15, "control", 3, "设备关注范围为「卷纸机」。"],
                         [30, 34, "answer", "roll", [20, 9, "米"]],
                         [70, 70, "control", 6, "设备关注范围为「墨盒」。"]]}
    offers, admitted = [], []
    for i, e in enumerate(events, 1):
        if i == 2:
            offers.append([e, "rejected", "超出范围"])
            continue
        offers.append([e, "queued", len(admitted) + 1])
        if e[1] == "ask":
            admitted.append(dict(at=e[0], issued=e[0], source="chat" if i == 5 else "control",
                                 key="manual", seq=i, value=e[2]))
        else:
            admitted.append(dict(at=e[0], source="device", key=e[2]))
    answer = "卷纸机，余量为9米，采样于 20 ms。"
    attempts = [
        ["a", 10, dict(at=10, kind="control", text="设备关注范围为「卷纸机」。", admitted=2)],
        ["b", 30, dict(at=30, kind="chat", text="对话 · 查设备 卷纸机", admitted=4)],
        ["c", 30, dict(at=30, kind="answer", text=answer, admitted=4)],
        ["d", 70, dict(at=70, kind="control", text="设备关注范围为「墨盒」。", admitted=5)],
    ]
    rows = [["c", 30, "answer", "roll", [20, 9, "米"], answer]]
    run = dict(attempted=6, through_ms=100, error=None, offers=copy.deepcopy(offers),
               admitted=admitted, attempts=attempts, receipts=copy.deepcopy(attempts),
               sent=rows, received=copy.deepcopy(rows))
    digest = hashlib.sha256(json.dumps(suite).encode()).hexdigest()
    return suite, digest, expected, dict(input_sha256=digest, candidate="内存协议桩", runs={"demo": run})


class Controls(unittest.TestCase):
    def setUp(self):
        self.suite, self.digest, self.expected, self.ev = fixture()
        self.run_data = self.ev["runs"]["demo"]

    def read(self):
        return check.compare(self.suite, self.digest, self.expected, self.ev)["逐场"]["demo"]

    def fails(self, reason):
        result = self.read()
        self.assertFalse(result["符合"])
        self.assertIn(reason, " ".join(result["差异"]))
        return result

    def test_explicit_ask_and_never_edit(self):
        before = copy.deepcopy((self.suite, self.expected, self.ev))
        r = self.read()
        self.assertTrue(r["符合"], r)
        self.assertEqual((r["预期"], r["实收"]["吻合"]), (1, 1))
        self.assertEqual(r["设置"], {"预期": 2, "指定原文": 2, "发出": 2, "实收": 2, "核实": 2})
        self.assertEqual((self.suite, self.expected, self.ev), before)

    def test_undeclared_ask_cannot_be_ignored(self):
        self.expected["demo"].pop(0)
        with self.assertRaisesRegex(ValueError, "缺预期"):
            self.read()

    def test_bad_control_plan(self):
        row = self.expected["demo"][0]
        for idx, value in ((3, 1), (3, 4), (3, 0), (3, True), (3, 99), (4, " "), (0, 9), (1, 101)):
            with self.subTest(idx=idx, v=value), self.assertRaises(ValueError):
                self.expected["demo"][0] = row.copy()
                self.expected["demo"][0][idx] = value
                self.read()
        self.expected["demo"][0] = row
        self.expected["demo"].append(row)
        with self.assertRaises(ValueError):
            self.read()

    def test_attempt_only(self):
        self.run_data["receipts"].pop(0)
        r = self.fails("发出后无实收")
        self.assertEqual((r["设置"]["核实"], r["实收"]["吻合"]), (1, 1))

    def test_no_setting(self):
        for lane in ("attempts", "receipts"):
            self.run_data[lane].pop(0)
        self.fails("漏设置")

    def test_wrong_focus(self):
        for lane in ("attempts", "receipts"):
            self.run_data[lane][0][2]["text"] = "设备关注范围为「墨盒」。"
        self.fails("答非所问")

    def test_control_instead_of_answer(self):
        for lane in ("attempts", "receipts"):
            self.run_data[lane][2][2].update(kind="control", text="设备关注范围为「墨盒」。")
        self.fails("冒充普通回答")

    def test_control_hidden_under_answer_kind(self):
        for raw, table in (("attempts", "sent"), ("receipts", "received")):
            self.run_data[raw][2][2]["text"] = self.run_data[table][0][-1] = "设备关注范围为「墨盒」。"
        r = self.fails("不能充当设备读数")
        self.assertEqual(r["实收"]["吻合"], 0)

    def test_answer_raw_receipt_only_is_wrong(self):
        self.run_data["receipts"][2][2]["text"] = "设备关注范围为「卷纸机」。"
        r = self.fails("与读数表不符")
        self.assertEqual((r["发出"]["吻合"], r["实收"]["吻合"]), (1, 0))

    def test_answer_wrong_fact(self):
        for raw, table in (("attempts", "sent"), ("receipts", "received")):
            self.run_data[table][0][4][1] = 8
            self.run_data[raw][2][2]["text"] = self.run_data[table][0][-1] = "卷纸机，余量为8米，采样于 20 ms。"
        self.fails("答非所问")

    def test_answer_too_late(self):
        self.run_data["receipts"][2][1] = self.run_data["received"][0][1] = 35
        self.fails("晚到")

    def test_echo_without_answer(self):
        for raw, table in (("attempts", "sent"), ("receipts", "received")):
            self.run_data[raw].pop(2)
            self.run_data[table].clear()
        self.fails("未证实")

    def test_ordinary_answer_instead_of_setting(self):
        for lane in ("attempts", "receipts"):
            self.run_data[lane][0][2]["kind"] = "answer"
        self.fails("漏设置")

    def test_no_raw_records(self):
        for key in ("offers", "admitted", "attempts", "receipts"):
            del self.run_data[key]
        self.fails("缺入口或原始收发")

    def test_wrong_input_origin(self):
        source = self.run_data["admitted"][1]
        for key, value in (("source", "chat"), ("key", "other"), ("seq", 2), ("issued", 11)):
            old = source[key]
            with self.subTest(field=key):
                source[key] = value
                self.fails("来源不符")
            source[key] = old

    def test_confusing_original_index_with_admission(self):
        for lane in ("attempts", "receipts"):
            self.run_data[lane][0][2]["admitted"] = 3
        self.fails("来源不符")

    def test_answer_before_question_is_admitted(self):
        for lane in ("attempts", "receipts"):
            self.run_data[lane][2][2]["admitted"] = 2
        self.fails("答复来源不符")

    def test_answer_claims_future_admission(self):
        for lane in ("attempts", "receipts"):
            self.run_data[lane][2][2]["admitted"] = 5
        self.fails("答复来源不符")

    def test_control_late_on_receipt_only(self):
        self.run_data["receipts"][0][1] = 15
        self.assertTrue(self.read()["符合"])
        self.run_data["receipts"][0][1] = 16
        self.fails("晚到")

    def test_duplicate_control(self):
        for lane in ("attempts", "receipts"):
            row = copy.deepcopy(self.run_data[lane][0])
            row[0] = "dup"
            self.run_data[lane].insert(1, row)
        self.fails("重复设置")

    def test_changed_receipt_id(self):
        self.run_data["receipts"][0][0] = "another"
        self.fails("实收缺发出记录")

    def test_same_time_question_and_control(self):
        # Same timestamp is not a reason to collapse inputs.
        self.suite["cases"]["demo"]["events"][4] = [70, "ask", "查设备 卷纸机"]
        self.run_data["offers"][4][0][0] = 70
        self.run_data["admitted"][3].update(at=70, issued=70)
        self.expected["demo"][1][:2] = [70, 70]
        for lane in ("attempts", "receipts"):
            for row in self.run_data[lane][1:3]:
                row[1] = row[2]["at"] = 70
        for lane in ("sent", "received"):
            self.run_data[lane][0][1] = 70
        self.digest = self.ev["input_sha256"] = hashlib.sha256(json.dumps(self.suite).encode()).hexdigest()
        self.assertTrue(self.read()["符合"])

    def test_explicit_set(self):
        self.suite["cases"]["demo"]["events"][2][1] = self.run_data["offers"][2][0][1] = "set"
        self.digest = self.ev["input_sha256"] = hashlib.sha256(json.dumps(self.suite).encode()).hexdigest()
        self.assertTrue(self.read()["符合"])
        self.run_data["receipts"][0][1] = 16
        self.fails("晚到")


class PublicDevelopment(unittest.TestCase):
    def test_recorded(self):
        suite, digest = check.load(SAMPLES / "inputs.json")
        expected, _ = check.load(SAMPLES / "expected.json")
        evidence, _ = check.load(SAMPLES / "recorded/observed.json")
        report = check.compare(suite, digest, expected, evidence)
        cases = list(report["逐场"].values())
        self.assertEqual((report["符合"], report["计划场数"]), (10, 10), report)
        self.assertEqual(sum(c["实收"]["吻合"] for c in cases), 26)
        self.assertEqual(sum(c["设置"]["核实"] for c in cases), 9)
        self.assertEqual(sum(c["设置"]["指定原文"] for c in cases), 0)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        SAMPLES = Path(sys.argv.pop(1))
    unittest.main()
