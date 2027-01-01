"""只读既有的两份开发树脚本收件。反例在内存中改写，不运行试台。"""
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
SOURCE = HERE / "runs"
check = run_path(str(HERE / "check_shift.py"))["check_shift"]


def altered(change, enabled=True):
    # Only mock the two reads. Recompute the input checksum in memory so a
    # disturbed event must also be detected by the actual scenario criteria.
    root = SOURCE / ("shift-on" if enabled else "shift-off")
    events = [json.loads(row) for row in (root / "events.jsonl").read_bytes().splitlines()]
    info = json.loads((root / "observed.json").read_bytes())
    change(events, info, info["terminal"])
    raw = b"".join(json.dumps(e).encode() + b"\n" for e in events)
    info["events"] = sha256(raw).hexdigest()
    files = {"events.jsonl": raw, "observed.json": json.dumps(info).encode()}
    with patch.object(Path, "read_bytes", lambda p: files[p.name]):
        return check(root, allow_once=enabled)


class ShiftChecks(unittest.TestCase):
    def test_records_and_independent_switch(self):
        for name, flag in (("shift-on", True), ("shift-off", False)):
            self.assertIn("7/7", check(SOURCE / name, allow_once=flag))
            with self.assertRaisesRegex(ValueError, "开关"):
                check(SOURCE / name, allow_once=not flag)

    def test_missing_evidence_is_unknown(self):
        for key in ("owner_reads", "recipients", "mail_checks", "process_status", "device_status"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "未知.*" + key):
                altered(lambda e, i, w: i.pop(key))
        for key in ("printed_ns", "mail_status", "reference", "previous"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "未知.*" + key):
                altered(lambda e, i, w: w[7].pop(key))

    def test_counterexamples(self):
        cases = [
            ("查阅对象", lambda e, i, w: i["mail_checks"][0].__setitem__(0, "m1")),
            ("直送范围", lambda e, i, w: i["recipients"][0].__setitem__(1, True)),
            ("本人单查", lambda e, i, w: i["owner_reads"].append(12)),
            ("校验处置", lambda e, i, w: i.update(process_status=[])),
            ("查信引用", lambda e, i, w: w[7].update(reference="R2")),
            ("查信引用", lambda e, i, w: w[7].update(previous="R2")),
            ("答复顺序", lambda e, i, w: w[7].update(text=w[7]["text"].replace("东架", "西架"))),
            ("答复顺序", lambda e, i, w: w[10].update(text=w[7]["text"])),
            ("答复顺序", lambda e, i, w: w[12].update(text="来信提醒已开启。")),
            ("答复顺序", lambda e, i, w: w[12].update(text="总设置已开启。来信提醒已开启。")),
            ("答复顺序", lambda e, i, w: w[12].update(text="总设置已暂停。来信提醒已暂停。")),
            ("答复顺序", lambda e, i, w: w[17].update(text=w[12]["text"])),
            ("答复顺序", lambda e, i, w: w[19].update(text=w[14]["text"])),
            ("缺少提醒", lambda e, i, w: w.pop(4)),
            ("重复", lambda e, i, w: w.append(dict(w[8], admitted=23))),
            ("内容错误", lambda e, i, w: w[4].update(text=e[6]["value"])),
            ("入队顺序", lambda e, i, w: w[5].update(admitted=16)),
            ("写完时刻", lambda e, i, w: w[7].update(printed_ns=e[11]["at"] * 1_000_000)),
            ("写完时刻", lambda e, i, w: w[19].update(printed_ns=e[-1]["at"] * 1_000_000)),
            ("输入 19", lambda e, i, w: e[18].update(value=20)),
            ("设备接入", lambda e, i, w: i["device_status"].pop()),
            ("23 条", lambda e, i, w: e.pop()),
            ("汇总", lambda e, i, w: i["summary"].update(answers=6)),
            ("顺序", lambda e, i, w: w.reverse()),
        ]
        for n, (why, change) in enumerate(cases, 1):
            with self.subTest(case=n), self.assertRaisesRegex(ValueError, why):
                altered(change)
        with self.assertRaisesRegex(ValueError, "答复顺序"):
            altered(lambda e, i, w: w[7].update(text=e[6]["value"]), False)

    def test_later_process_still_in_mail_only_window(self):
        def move_proof(events, info, writes):
            events[8], events[9] = events[9], events[8]
            at = events[8]["at"] + 100
            events[9]["at"] = at
            info.update(owner_reads=[9], process_status=[[10, "queued"]])
            proof = writes.pop(5)
            proof.update(at=at, printed_ns=at * 1_000_000, admitted=10)
            writes[5]["admitted"] = writes[6]["admitted"] = 9
            writes.insert(7, proof)

        self.assertIn("3/3", altered(move_proof))


if __name__ == "__main__":
    unittest.main()
