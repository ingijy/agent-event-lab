"""Run with the same installed Python as live_print.py. No captures left on disk."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from runpy import run_path
import unittest
from unittest.mock import patch

from eventlab.replay import snapshot

live = run_path(str(Path(__file__).with_name("live_print.py")))


class PrintRoom(unittest.TestCase):
    def test_demo(self):
        for allowed in (False, True):
            with self.subTest(allow_once=allowed), redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()):
                session, totals = live["run"](demo=True, capture=True, allow_once=allowed)
                events, info = snapshot(session)  # native replay of the actual clock and write boundaries
                self.assertEqual((totals["received"], totals["calls"], totals["unanswered"]), (18, 0, 0))
                self.assertEqual(info["recipients"], [[4, True], [7, False], [8, True], [16, False], [18, True]])
                self.assertIn("/开", events[6].value)
                self.assertEqual([e.value for e in events if e.source == "control"], ["暂停所有提醒", "恢复全部提醒"])
                rows = info["terminal"]
                self.assertEqual(len(output.getvalue().splitlines()), len(rows))
                self.assertNotIn("西架", output.getvalue())
                self.assertEqual(output.getvalue().count("东架"), int(allowed))
                answers = [r for r in rows if r["kind"] == "answer"]
                self.assertEqual(len(answers), 8)
                for row, term in zip(answers, ("24张", "北架", "已暂停", "东架" if allowed else "未读取",
                                              "未读取", "3张", "北架", "失效")):
                    self.assertIn(term, row["text"])
                self.assertLess(answers[0]["printed_ns"], events[3].at * 1_000_000)
                self.assertLess(answers[1]["printed_ns"], events[-1].at * 1_000_000)
                self.assertNotIn("北架", answers[-1]["text"])
                self.assertEqual([r["admitted"] for r in rows if r["kind"] == "push"], [4, 16, 18])

    def test_manual_exit_does_not_run_demo(self):
        with patch.object(live["Keyboard"], "poll", side_effect=["/停", "退出"]), redirect_stdout(StringIO()):
            session, _ = live["run"](capture=True)
        events, _ = snapshot(session)
        self.assertEqual([e.value for e in events if e.source == "control"], ["暂停所有提醒"])


    def test_noninteractive_capture_never_calls_external_provider(self):
        for flag in ("demo","math","capture"):
            with self.assertRaises(ValueError):
                live["run"](provider=lambda job: self.fail("unexpected request"), **{flag:True})

    def test_new_ordinary_question_and_partial_reference(self):
        prompts = []
        def reply(job):
            prompts.append(job.messages())
            return live["Reply"]("已收到", usage=(17,3),finish_reason="stop")
        with patch.object(live["Keyboard"],"poll",side_effect=["小书店，拟定一份清单。","取消刚才书店的问题","退出"]),redirect_stdout(StringIO()),redirect_stderr(StringIO()):
            app, result=live["run"](provider=reply,slots=2,focus=True)
        self.assertEqual(len(prompts),1)
        self.assertEqual(prompts[0][1]["content"],"小书店，拟定一份清单。")
        self.assertFalse(result.get("superseded"))
        self.assertEqual(app.usage()["total"],20)

    def test_failed_turn_does_not_hide_billing_or_publish_fragment(self):
        for reason, usage, total in [("length", (18,11), "29"), ("error",None,"未知")]:
            with self.subTest(reason=reason), patch.object(live["Keyboard"],"poll",side_effect=["请写封信","退出"]), redirect_stdout(StringIO()) as out,redirect_stderr(StringIO()) as err:
                with self.assertRaisesRegex(RuntimeError,"未交付"):
                    live["run"](provider=lambda job: live["Reply"]("未核准的碎片",usage=usage,finish_reason=reason))
                self.assertNotIn("未核准的碎片",out.getvalue()+err.getvalue())
                self.assertEqual(err.getvalue().count("总 Token "+total),1)
                self.assertEqual("输出上限" in err.getvalue(), reason=="length")
                self.assertIn("用量未报",err.getvalue())

    def test_device_command_cannot_replace_an_ordinary_task(self):
        sent=[]
        def answer(job):
            sent.append(job.events[0].value)
            return live["Reply"]("保留的结果",usage=(12,6),finish_reason="stop")
        with patch.object(live["Keyboard"],"poll",side_effect=["拟计划","上一问作废，改查设备 相纸","退出"]),redirect_stdout(StringIO()) as out,redirect_stderr(StringIO()):
            app,result=live["run"](provider=answer)
        self.assertEqual(sent,["拟计划"])
        self.assertNotIn("superseded",result)
        self.assertIn("待确认",out.getvalue())
        self.assertEqual(app.usage()["total"],18)

if __name__ == "__main__":
    unittest.main()
