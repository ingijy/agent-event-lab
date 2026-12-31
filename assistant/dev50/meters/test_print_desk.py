"""只核对合成输入与本机接收器。不同进程的毫秒数无须相同。"""
from dataclasses import asdict
import json
import sys
import unittest

from eventlab.devices import MeterSession, MeterSpec
from eventlab.ingress import LiveInbox
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from print_desk import run


def collect(options):
    received = []

    def write(note):
        received.append(asdict(note))
        return True

    desk, letters = run(**options, receive=write, capture=True)
    # recipient 是信箱端口的属性，不在普通 asdict(event) 的结果中。
    flags = {(e.key, e.seq): e.recipient for e in letters}
    rows = [dict(e) for e in desk.events]
    for row in rows:
        if row["source"] == "inbox":
            row["direct"] = flags[row["key"], row["seq"]]
    return dict(options=options, ingress=desk.source.status(), summary=desk.summary(),
                inputs=rows, receiver=received, writes=desk.writes)


class PrintDesk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runs = {name: collect(args) for name, args in [
            ("base", {}), ("recipients", dict(east=False)), ("paper", dict(sheets=26)),
            ("film", dict(film=16)), ("delivery", dict(delivery="装订室"))]}

    def test_receipts(self):
        for name, case in self.runs.items():
            with self.subTest(name=name):
                rows, notes = case["inputs"], case["receiver"]
                self.assertTrue(case["ingress"]["complete"])
                self.assertEqual((len(rows), case["summary"]["calls"]), (18, 0))
                times = [r["at"] for r in rows]
                self.assertEqual(times, sorted(times))
                # 回执上已经消费的行数能区分同一毫秒内的先后。
                self.assertEqual([(n["kind"], n["admitted"]) for n in notes], [
                    ("control", 3), ("control", 6), ("chat", 10), ("answer", 10),
                    ("chat", 11), ("answer", 11), ("chat", 12), ("answer", 12),
                    ("control", 13), ("chat", 16), ("answer", 16), ("push", 18)])
                for note, captured in zip(notes, case["writes"], strict=True):
                    expected = {k:v for k,v in captured.items() if k != "printed_ns"}
                    if note["kind"] in ("chat", "answer", "control"):
                        turn = rows[note["admitted"] - 1]
                        self.assertEqual(turn["source"], "control" if note["kind"]=="control" else "chat")
                        expected.update(owner_key=turn["key"], input_seq=turn["seq"])
                    self.assertEqual(note, expected)
                    self.assertGreaterEqual(captured["printed_ns"], note["at"] * 1_000_000)
                    self.assertGreaterEqual(note["at"], times[note["admitted"] - 1])
                self.assertIn("已结束临时暂停", notes[8]["text"])
                self.assertIn("只提醒直接提到我的消息", notes[8]["text"])
                self.assertLess(times[12], times[5] + 600_000)
                self.assertEqual(rows[13]["source"], "group")
                visible = "\n".join(n["text"] for n in notes)
                self.assertNotIn(rows[13]["value"], visible)

    def test_each_change_reaches_receiver(self):
        for name, case in self.runs.items():
            with self.subTest(name=name):
                rows, notes = case["inputs"], case["receiver"]
                east, west, fresh = (r for r in rows if r["source"] == "inbox")
                self.assertEqual([east["direct"], west["direct"], fresh["direct"]],
                                 [name != "recipients", name == "recipients", True])
                wanted, other = (west, east) if name == "recipients" else (east, west)
                self.assertIn(wanted["value"], notes[3]["text"])
                self.assertIn("未读取正文", notes[5]["text"])
                visible = "\n".join(n["text"] for n in notes)
                self.assertEqual(visible.count(wanted["value"]), 1)
                self.assertNotIn(other["value"], visible)
                self.assertEqual(notes[-1]["text"], "请把成品交到" +
                                 ("装订室" if name == "delivery" else "前台") + "。")
                samples = [r for r in rows if r.get("operation") == "sample"]
                self.assertEqual([(r["key"], r["seq"], r["value"]) for r in samples], [
                    ("paper", 1, 48), ("film", 1, 32), ("paper", 2, 26 if name == "paper" else 3),
                    ("film", 2, 16 if name == "film" else 8), ("film", 3, 1)])
                last = -1
                for r in samples:
                    self.assertLess(last, r["sample_ms"])
                    self.assertLessEqual(r["sample_ms"], r["at"])
                    last = r["sample_ms"]
                for r, note, device, unit in [(samples[2], notes[7], "相纸盒", "张"),
                                              (samples[3], notes[10], "覆膜卷", "米")]:
                    self.assertIn(device, note["text"])
                    self.assertIn(f'为{r["value"]}{unit}，采样于 {r["sample_ms"]} ms', note["text"])
                self.assertEqual("偏低" in notes[7]["text"], name != "paper")

    def test_unfiltered_roll_can_alert(self):
        box, notes = LiveInbox(), []
        desk = MeterSession(box, {"film": MeterSpec("覆膜卷", "余量", "米", 50, 3, 90_000)},
                            receiver=lambda n: notes.append(n) is None)
        roll = desk.open("film")
        roll.post(1, box.clock(), 1)
        box.close()
        desk.run(None, max_calls=0)
        self.assertEqual([n.kind for n in notes], ["push"])
        self.assertIn("覆膜卷，余量偏低，当前为1米", notes[0].text)

    def test_rejected_write_fails_run(self):
        for refused in ("control", "answer", "push"):
            with self.subTest(refused=refused), self.assertRaisesRegex(OSError, "接收器"):
                run(receive=lambda n: n.kind != refused)


if __name__ == "__main__":
    record = "--record" in sys.argv
    if record:
        sys.argv.remove("--record")
    result = unittest.main(exit=False).result
    if not result.wasSuccessful():
        raise SystemExit(1)
    if record:
        print(json.dumps(PrintDesk.runs, ensure_ascii=False, indent=2))
