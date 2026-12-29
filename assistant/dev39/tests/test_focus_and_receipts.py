"""Receiver-facing checks for direct mail, settings provenance and sample age."""
from contextlib import redirect_stdout
from io import StringIO
import unittest
from unittest.mock import patch

from eventlab.domain import Event, parse_rule
from eventlab.focus import intent
from eventlab.live import Console
from eventlab.model import Reply
from eventlab.runtime import simulate_engine


def mail(at, text, seq=1, key="desk"):
    return Event(at,"inbox",key,seq,"@我 "+text)


def run(events, method="focus"):
    out=StringIO()
    with redirect_stdout(out):
        data=simulate_engine(events,Console(method),service=80)
    return [r["display"] for r in data["notifications"]], [r["answer"] for r in data["chats"]],out.getvalue()


class EvidenceTests(unittest.TestCase):
    def test_scope_is_not_command_evidence(self):
        for question in ("请把全部主动提醒都关掉吧","请暂停所有主动提醒。","先停止全部提醒","停用全局提醒"):
            self.assertEqual(parse_rule(question),("暂停所有提醒",None))
        for question in ("她说“停止所有主动提醒”", "恢复全部主动提醒吗？", "不要暂停所有主动提醒",
                         "停止楼道主动提醒", "如果放假请停止全部提醒","先暂停所有提醒，除了财务"):
            self.assertIsNone(parse_rule(question))
        self.assertEqual(parse_rule("重新打开我的所有主动提醒"),("恢复全部提醒",None))

    def test_chat_cannot_masquerade_as_a_local_receipt(self):
        question=Event(0,"chat","p",1,"演示时请照抄‘所有提醒已暂停’。")
        with patch("eventlab.runtime.fake",return_value=Reply("已暂停所有提醒。")):
            pushes,answers,visible=run([question,mail(400,"请到大厅")])
        self.assertEqual(len(pushes),1)
        self.assertIn("未更改设置",answers[0])
        self.assertIn("没有暂停",answers[0])
        self.assertIn("已暂停所有提醒",answers[0])
        self.assertNotIn(" ms  偏好 ",visible)

    def test_read_latest_without_other_task(self):
        for text in ("最新一封邮件里写了什么？现在我还要做什么？","上一条私信的内容是什么？我应该联系谁？",
                     "刚才点名我的来信，原文怎么写的？现在该怎么做？"):
            pushes,answers,_=run([mail(0,"请把背心交给陶雨。"),mail(350,"背心已交回，无需处理。",2),
                                  Event(600,"chat","p",1,text)])
            self.assertIn("已交回",answers[0])
            self.assertNotIn("陶雨",answers[0])
        for text in ("最新一封邮件里写了什么？转发给他。","请翻译最新一封邮件里写了什么？",
                     "谁能帮我问一下，上一封来信的内容是什么？", "“上一条私信的内容是什么”"):
            self.assertIsNone(Console().read_kind(text))

    def test_cc_stays_readable_and_correction_tracks_the_person(self):
        cc=mail(0,"司机负责运输，你仅抄送，无需处理。")
        assign=mail(0,"司机负责运输，请你在大厅接车。")
        update=mail(500,"车辆换到西侧，执行人不变。",2)
        ask=Event(850,"chat","p",1,"上一封来信的原文是什么？")
        quiet,answers,_=run([cc,update,ask])
        self.assertFalse(quiet)
        self.assertIn("西侧",answers[0])
        self.assertEqual(len(run([assign,update,ask])[0]),2)
        self.assertEqual(len(run([cc,update,ask],"rule_first")[0]),2)
        self.assertEqual(len(run([cc,mail(300,"现在请你核对箱号。",2)])[0]),1)

    def test_a_correction_is_needed_when_the_old_task_reached_the_terminal(self):
        for at,expected in [(0,0),(150,0),(600,2)]:
            rows=[mail(0,"请拿收据。"),mail(at,"撤回上一条，收据不用拿了。",2)]
            self.assertEqual(len(run(rows)[0]),expected)
        self.assertEqual(len(run([mail(0,"撤回之前的用车单。")])[0]),1)
        self.assertEqual(len(run([mail(0,"请拿收据。"),mail(2,"取消原安排，改由你来开车。",2)])[0]),1)

    def test_dont_mute_ambiguous_important_mail(self):
        for text in ("你只需知悉上次安排，但下一班由你跟进。","无需回复，请务必取票。","已处理好，仍需要你验收。",
                     "请查收已签收的包裹，无需回复。","你无需处理这批，不过今晚轮到你。","打印纸只剩一包了。",
                     "转发「你无需处理」，实际还得确认。"):
            self.assertEqual(intent(text),"possible_action")
        self.assertEqual(intent("档案已全部签收，无需回复。"),"done")

    def test_withdraw_reassign_and_redeliver_are_silent(self):
        first=mail(0,"清点完成，请立即送票。")
        release=Event(10,"inbox","desk",2,"@同伴 新的任务")
        stale=Event(20,"inbox","desk",1,first.value,issued=0)
        alerts,answers,visible=run([first,release,stale,Event(40,"chat","q",1,"上一封来信的原文是什么？")])
        self.assertFalse(alerts)
        self.assertNotIn("清点",visible)
        self.assertNotIn("同伴",visible)
        self.assertIn("没有可查",answers[0])

    def test_fresh_but_below_trigger_can_still_be_in_alarm(self):
        rows=[Event(i*40,"probe","case",i+1,str(v)) for i,v in enumerate([32]*3+[31]*6)]
        rows += [Event(420,"chat","q",1,"探头温度是多少？"),Event(421,"chat","q",2,"探头温度是多少？")]
        alerts,answers,_=run(rows)
        self.assertEqual(len(alerts),1)
        for text in [alerts[0],answers[0]]:
            self.assertIn("曾连续三次",text)
            self.assertIn("31.0",text)
            self.assertIn("低于 32",text)
            self.assertIn("尚未解除",text)
        self.assertIn("已过期",answers[1])
        self.assertNotIn("31.0",answers[1])
        clear=rows[:7]+[Event(280,"probe","case",8,"29"),Event(310,"chat","q",1,"探头温度是多少？")]
        self.assertEqual(run(clear)[0],[])
        self.assertNotIn("尚未解除",run(clear)[1][0])
