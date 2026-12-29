"""离线复验。装好同版 eventlab 后用 python -I -B -X utf8 test_mail_desk.py。"""
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch

from eventlab import replay


desk = runpy.run_path(str(Path(__file__).with_name("mail_desk.py")))
Desk, DEMO, SHOP = desk["Desk"], desk["DEMO"], desk["SHOP"]


class DeskTests(unittest.TestCase):
    def trial(self, lines, *, allow=False, meters=True):
        box = Desk(lines, False, True, allow_once=allow, meters=meters)
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(StringIO()):
            summary = box.session.run(None, max_calls=0)
        self.assertEqual(summary["calls"], 0)
        self.assertEqual(summary["received"], len(lines) + len(box.ports))
        self.events, self.info = replay.snapshot(box.session)
        self.assertEqual(summary, self.info["summary"])
        rows = self.info["terminal"]
        self.assertEqual(out.getvalue().splitlines(), [
            f"{r['at']:6} ms  {r['label']}  {r['text']}" for r in rows])
        self.answers = [r["text"] for r in rows if r["kind"] == "answer"]
        self.pushes = [r for r in rows if r["kind"] == "push"]
        self.assertEqual((summary["answers"], summary["alerts"]), (len(self.answers), len(self.pushes)))
        return out.getvalue()

    def test_legacy_demo(self):
        text = self.trial(DEMO, allow=True, meters=False)
        self.assertEqual(self.info["format"], "eventlab.local/5")
        self.assertEqual((len(DEMO), len(self.answers), len(self.pushes)), (11, 5, 1))
        self.assertEqual(text.count("彩排在东厅"), 1)
        self.assertEqual(text.count("未读取正文"), 3)
        self.assertIn("灯光在二楼", text)
        self.assertNotIn("三楼", text)
        self.assertNotIn("西厅", text)

    def test_shop_with_and_without_once(self):
        for allow in (False, True):
            with self.subTest(allow=allow):
                text = self.trial(SHOP, allow=allow)
                self.assertEqual(self.info["format"], "eventlab.local/6")
                self.assertEqual((len(self.events), len(self.answers)), (16, 7))
                self.assertEqual([r["label"] for r in self.pushes], ["提醒", "提醒", "更正"])
                self.assertEqual(self.pushes[0]["reference"], self.pushes[2]["reference"])
                self.assertIn("8毫升", self.pushes[1]["text"])
                self.assertNotIn("仓库", text)
                self.assertNotIn("西台", text)
                self.assertEqual(text.count("东台"), int(allow))
                self.assertIn("未读取正文", self.answers[1])
                self.assertIn("未读取正文", self.answers[3])
                self.assertIn("3张", self.answers[4])
                self.assertIn("8毫升", self.answers[5])
                self.assertIn("已暂停", self.answers[6])
                self.assertEqual([r[1] for r in self.info["device_status"]],
                                 ["open", "accepted", "open", "accepted"])

    def test_change_recipient_only(self):
        for a, b, target, other in (("普通", "直送", "松林", "河堤"), ("直送", "普通", "河堤", "松林")):
            text = self.trial(["本人 /停", f"{a} @我 /开 海报在河堤。", f"{b} 海报在松林。",
                               "本人 只查一次来信 海报", "本人 查来信 海报", "本人 /查"], allow=True)
            self.assertIn(target, self.answers[0])
            self.assertNotIn(other, text)
            self.assertIn("未读取正文", self.answers[1])
            self.assertIn("已暂停", self.answers[-1])
            self.assertFalse(self.pushes)

    def test_update_then_withdraw_same_letter(self):
        self.trial(["普通 另件", "直送 封面送南台。", "本人 查来信 封面", "更新 2 封面送西台。",
                    "本人 刚才那封有更新吗？", "撤回 2", "本人 刚才那封有更新吗？", "本人 查来信 封面"])
        self.assertIn("南台", self.answers[0])
        self.assertIn("西台", self.answers[1])
        self.assertIn("失效", self.answers[2])
        self.assertIn("未读取正文", self.answers[3])
        self.assertEqual([r["reference"] for r in self.pushes], ["R1", "R2", "R2"])
        self.assertEqual(self.info["mail_checks"][-1][1:], [3, "invalidate", True])

    def test_muted_mail_cannot_change_device_or_global_settings(self):
        text = self.trial(["本人 /停", "本人 只关注设备 蓝墨", "普通 本人 /开", "直送 恢复设备关注",
                           "蓝墨 0", "相纸 0", "本人 查看设备关注", "本人 /查", "本人 查设备 相纸"])
        self.assertNotIn("恢复设备关注", text)
        self.assertIn("蓝墨", self.answers[0])
        self.assertIn("已暂停", self.answers[1])
        self.assertIn("0张", self.answers[2])
        self.assertFalse(self.pushes)
        self.assertEqual(self.info["meters"]["owner_controls"], [2])

    def test_only_selected_device_alerts_and_reads_are_current(self):
        self.trial(["本人 只关注设备 相纸", "蓝墨 7", "相纸 5", "相纸 4", "本人 查设备 蓝墨",
                    "相纸 100", "相纸 2", "本人 相纸现在还剩多少？"])
        self.assertEqual(len(self.pushes), 2)
        self.assertIn("5张", self.pushes[0]["text"])
        self.assertIn("2张", self.pushes[1]["text"])
        self.assertIn("7毫升", self.answers[0])
        self.assertIn("2张", self.answers[1])

    def test_fast_piped_readings_and_replay(self):
        for last in (4, 57):
            self.trial(["本人 /停", "本人 查设备 蓝墨", "蓝墨 11", "蓝墨 72",
                        f"蓝墨 {last}", "本人 查设备 蓝墨"])
            self.assertIn("未知", self.answers[0])
            self.assertIn(f"{last}毫升", self.answers[1])
            samples = [e for e in self.events if e.source == "device" and e.operation == "sample"]
            self.assertEqual([e.value for e in samples], [11, 72, last])
            self.assertTrue(all(b.sample_ms > a.sample_ms for a, b in zip(samples, samples[1:])))
            changed = list(self.events)
            changed[-2] = replace(samples[-1], value=15)
            with self.assertRaises(ValueError):
                replay.verify(changed, self.info)

    def test_invalid_rows_do_not_open_or_enqueue(self):
        box = Desk([], False, False)
        for bad in ("蓝墨 -1", "蓝墨 1.5", "相纸 101", "相纸 0 /开", "蓝墨 ", "黑墨 3",
                    "本人 /错", "普通 ", "直送 换\n行", "直送 " + "字" * 2001, "撤回 1", "改派 0 文"):
            with self.subTest(line=bad[:20]), self.assertRaises(ValueError):
                box.submit(bad)
        self.assertEqual(box.status()["accepted"], 0)
        self.assertFalse(box.ports or box.letters)
        with redirect_stderr(StringIO()):
            box.submit("普通  第三张 ")
        self.assertEqual(box.pop_due(box.clock()).value, " 第三张 ")

    def test_interactive_help_and_recovery(self):
        stdin = StringIO("帮助\n蓝墨 -1\n本人 /查\n退出\n")
        stdin.isatty = lambda: True
        with patch.object(sys, "argv", ["mail_desk.py"]), patch.object(sys, "stdin", stdin), \
                redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            desk["main"]()
        first, help_page, rest = err.getvalue().split("试桌 > ", 2)
        self.assertTrue(first.strip().endswith("本人 /查"))
        self.assertNotIn("/开", first)
        self.assertIn("单次查信已关闭", first)
        self.assertTrue(help_page.strip().endswith("本人 /查"))
        self.assertIn("未接收", rest)
        self.assertIn("答复", out.getvalue())

    def test_opt_in_cannot_be_abbreviated_or_inferred(self):
        for flags in ([], ["--allow-once"], ["--stdin", "--allow"], ["--demo", "--allow-once"]):
            with patch.object(sys, "argv", ["mail_desk.py", *flags]), patch.object(sys, "stdin", StringIO()), \
                    redirect_stderr(StringIO()), self.assertRaises(SystemExit) as err:
                desk["main"]()
            self.assertEqual(err.exception.code, 2)

    def test_unsupported_question_fails_without_losing_later_input(self):
        self.trial(["本人 /停", "本人 一加一等于几？", "本人 /查"])
        self.assertEqual(self.info["summary"]["unanswered"], 1)
        self.assertEqual(len(self.answers), 1)
        self.assertIn("已暂停", self.answers[0])

    def test_personal_turns_never_count_mail_or_device_rows(self):
        self.trial(["本人 /查", "普通 二楼自取。", "相纸 40", "本人 天空是什么颜色？", "本人 /查"])
        self.assertEqual([e.seq for e in self.events if e.source in ("chat","control")], [1, 2, 3])
        failure, = [r["text"] for r in self.info["terminal"] if r["kind"] == "failure"]
        self.assertIn("第 2 条本人输入", failure)
        self.assertEqual(len(self.answers), 2)

    def test_desk_self_help_is_actionable_only_on_the_operator_line(self):
        stdin = StringIO("/停\n普通 /开\n直送 /开\n蓝墨 18\n蓝墨 8\n本人 查设备 蓝墨\n/查\n退出\n")
        with patch.object(sys, "argv", ["mail_desk.py", "--stdin"]), patch.object(sys, "stdin", stdin), \
                redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            desk["main"]()
        self.assertIn("接收 7 行。本人 3，来信及修订 2，读数 2。另有 1 次设备接入。共处理 8 条", err.getvalue())
        self.assertIn("8毫升", out.getvalue())
        self.assertTrue(out.getvalue().strip().endswith("已暂停所有提醒。"))
        self.assertNotIn("恢复全部提醒", out.getvalue())
        self.trial(["/停", "/开", "/查"])
        self.assertIn("所有提醒类别已开启", self.answers[-1])

    def test_unconfirmed_write_cannot_be_counted(self):
        box = Desk(["本人 /查"], False, True)
        box.session.receiver = lambda message: False
        with self.assertRaises(OSError):
            box.session.run(None, max_calls=0)
        self.assertFalse(box.session.writes or box.session.deliveries)


if __name__ == "__main__":
    unittest.main(verbosity=2)
