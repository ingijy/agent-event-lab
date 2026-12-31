"""Policy composition, opportunity for clarification, and the single-turn boundary."""
from collections import deque
import unittest

from eventlab import replay
from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.mail_settings import MailSetting, mail_setting
from eventlab.mailboxes import Mailboxes
from eventlab.owner import OwnerInput, user_turn
from eventlab.session import Session


class Queue(Mailboxes):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.script and (deadline is None or self.script[0][0]<=deadline):
            self.now,role,text=self.script.popleft()
            if role=="source":
                self.mailbox("alpha").post("event",1,text,direct=True)
            elif role=="meter":
                self.meter.post(1,self.now,4)
            else:
                key="manual" if role=="ask" else role
                self.turns[key]=1+self.turns.get(key,0)
                self.owner(self,key).post(self.turns[key],text)
            if not self.script:
                self.close()
        elif deadline is not None:
            if deadline<=self.now:raise RuntimeError("clock stalled")
            self.now=deadline


def conversation(steps, *, meters=True, on=True, route="rule_first"):
    checks=[]
    def approve(*request):
        checks.append(request)
        return True
    stream=Queue({"alpha":approve},explicit_recipients=True)
    stream.script=deque(steps)
    stream.turns={}
    stream.owner=MeterOwner if meters else OwnerInput
    notes=[]
    opts=dict(window=80,method=route,capture=True,receiver=lambda n:notes.append(n) is None,
              allow_once=on,track_mail=True,on_chat_limit="report")
    if meters:
        app=MeterSession(stream,{"film":MeterSpec("胶卷","余量","卷",90,6,7000)},**opts)
        stream.meter=app.open("film")
    else:
        app=Session(stream,**opts)
    result=app.run(None,max_calls=0)
    if not result["unanswered"]:
        assert result==replay.verify(*replay.snapshot(app))
    return [n for n in notes if n.kind!="chat"],checks


BASE=[(0,"ask","暂停邮件提醒"),(100,"source","请把展签送到银柜第六格。")]
ONCE="只查一次来信 展签"


class TestTurnPolicy(unittest.TestCase):
    def test_clauses_can_be_composed_in_both_orders(self):
        for verb,expected in (("停止",True),("恢复",False)):
            for target in ("电子邮件推送","来信提醒","新信件通知"):
                command=verb+target
                for scope in ("别动别的设置","保持其他偏好","其余的提醒照旧"):
                    for text in (command+"，"+scope,scope+"。"+command):
                        self.assertEqual(mail_setting(text),MailSetting(expected),text)
                        self.assertEqual(user_turn(text)[0],"control",text)

    def test_now_is_not_an_unbounded_reason_eraser(self):
        for context in ("我正在忙","今天在忙","眼下我在忙呢","我这边忙着"):
            self.assertEqual(mail_setting(context+"，暂停来信通知。"),MailSetting(True))
        for context in ("明天在忙","我忙的时候","她今天在忙","假如我在忙","我正在忙半小时",
                        "我正忙着翻译","他说我忙着","从今天到明天","我不忙","消息转述"):
            for cmd in ("恢复来信通知","暂停来信通知"):
                self.assertIsNone(mail_setting(context+"，"+cmd))
        for scope in ("保持其他","保持其他通知","别的全部打开","只保持工作邮箱","其他都关"):
            self.assertIsNone(mail_setting("恢复来信通知，"+scope))
        self.assertIsNone(mail_setting("还有通知，恢复邮件提醒，其他不变"))
        self.assertIsNone(mail_setting("保持其他偏好，恢复邮件提醒，其他不变"))

    def test_failed_request_is_a_local_turn_not_a_new_authorization(self):
        for prompt in (ONCE,"请帮我看一下寄展签的那封信。"):
            for meters in (False,True):
                for on in (False,True):
                    notes,checks=conversation(BASE+[(200,"ask",prompt),(290,"ask","我到了，应该去哪里拿？")],
                                              meters=meters,on=on)
                    self.assertIn("未读取正文",notes[-1].text)
                    self.assertNotIn("银柜",notes[-1].text)
                    self.assertEqual(len(checks),int(on and prompt==ONCE))

    def test_other_readers_and_topic_change_keep_precedence(self):
        for line,term in (("/查","来信提醒已暂停"),("查设备 胶卷","4卷"),("现在去哪个门？","未确认")):
            notes,checks=conversation(BASE+[(110,"meter",None),(230,"ask",ONCE),(270,"ask",line)])
            self.assertIn(term,notes[-1].text)
            self.assertEqual(len(checks),1)
        for role,line in (("ask","十七加五等于多少？"),("ask","请帮我翻译这段话？"),
                          ("another","我接下来做什么？")):
            notes,_=conversation(BASE+[(200,"ask",ONCE),(330,role,line)])
            self.assertEqual(notes[-1].kind,"failure")
            self.assertIn("普通问答",notes[-1].text)

    def test_non_owner_notifications_do_not_consume_but_a_new_turn_does(self):
        notes,_=conversation(BASE+[(210,"ask",ONCE),(230,"meter",None),
                                   (360,"ask","那要带什么？"),(500,"ask","那要带什么？")])
        self.assertIn("未读取正文",notes[-2].text)
        self.assertEqual(notes[-1].kind,"failure")
        notes,_=conversation(BASE+[(200,"ask",ONCE),(300,"ask","恢复邮件提醒"),(450,"ask","那要带什么？")])
        self.assertEqual(notes[-1].kind,"failure")

    def test_keyboard_quote_loss_does_not_create_a_grant(self):
        a="就这一次，请把含有「展签」的那封邮件按原文念给我听。"
        for line,allowed in ((a,True),(a.replace("「","").replace("」",""),False)):
            notes,checks=conversation(BASE+[(180,"ask",line),(230,"ask","查来信 展签")])
            self.assertEqual("银柜" in notes[-2].text,allowed)
            self.assertEqual(len(checks),int(allowed))
            self.assertIn("未读取正文",notes[-1].text)


class TestMailPlans(unittest.TestCase):
    def test_public_recovery_and_next_delivery(self):
        # Publicly returned failure, plus replacement activities and senders.
        for line in ("排练结束了，以后有新邮件就照旧提醒我。",
                     "巡检刚结束，来信到了就通知我。",
                     "我想恢复来信推送，其余设置不变。",
                     "其他提醒原样，核算结束啦，只恢复邮件提醒。"):
            for route in ("rule_first", "focus"):
                for meters in (True, False):
                    with self.subTest(line=line, route=route, meters=meters):
                        notes, checks = conversation([
                            (0, "ask", "暂停邮件提醒"), (90, "ask", line),
                            (170, "source", "请收好 187 号画框。"), (900, "ask", "/查")
                        ], route=route, meters=meters)
                        self.assertEqual([n.kind for n in notes], ["control", "control", "push", "answer"])
                        self.assertIn("已开启", notes[1].text)
                        self.assertIn("187", notes[2].text)
                        self.assertEqual(len(checks), 1)

    def test_reporting_condition_and_future_dont_become_coverage(self):
        for condition in ("等巡检结束了", "如果下课了", "巡检还没结束", "他说巡检结束了",
                          "上次巡检结束了", "以后活动结束了", "一旦校对结束了", "交代我等散会",
                          "比如排练结束了", "要求巡检结束了", "我想问活动结束了"):
            for request in ("恢复来信提醒", "以后有邮件就提醒我"):
                line = condition + "，" + request
                self.assertEqual(user_turn(line)[0], "chat", line)
                self.assertIsNone(mail_setting(line))
        for request in ("以后有老板的邮件就通知我", "我想了解恢复来信提醒", "只恢复来信提醒",
                        "新邮件到了就通知她", "恢复来信提醒一分钟", "我想恢复吗？",
                        "如果收到新邮件，就开来信通知", "只要收到新邮件就通知我并发给他"):
            self.assertEqual(user_turn(request)[0], "chat", request)

    def test_keep_other_channels_resolves_against_real_coverage(self):
        for keep in ("保持别的提醒", "保持其余渠道", "保持其他通知"):
            line = "请帮我恢复来信通知，" + keep
            self.assertIsNone(mail_setting(line))
            for prefix in ("暂停所有提醒", "只提醒直接提到我的消息", "接下来5分钟暂停所有提醒"):
                notes, checks = conversation([(0, "ask", prefix), (20, "ask", "暂停邮件提醒"),
                    (80, "ask", line), (120, "source", "确认领走工具。"), (550, "ask", "/查")])
                self.assertEqual(notes[2].kind, "notice", prefix)
                self.assertIn("没有改设置", notes[2].text)
                self.assertIn("来信提醒已暂停", notes[-1].text)
                self.assertFalse(checks)
            notes, checks = conversation([(0, "ask", "暂停邮件提醒"), (80, "ask", line),
                (120, "source", "确认领走工具。"), (550, "ask", "/查")])
            self.assertEqual([n.kind for n in notes], ["control", "control", "push", "answer"])
            self.assertEqual(len(checks), 1)

    def test_missing_time_asks_before_mute_and_receipt_can_be_acted_on(self):
        notes, _ = conversation([(0, "ask", "暂时停止电子邮件提醒。"),
            (100, "ask", "接下来5分钟暂停邮件提醒"), (150, "ask", "/查"),
            (290, "ask", "只恢复邮件提醒，其他设置不变。"), (380, "ask", "/查")])
        self.assertIn("多久", notes[0].text)
        self.assertIn("接下来5分钟暂停邮件提醒", notes[0].text)
        self.assertIn("300100", notes[2].text)
        self.assertIn("已开启", notes[3].text)
        self.assertNotIn("暂停来信", notes[-1].text)

    def test_clarification_grants_nothing_and_never_looks_up_a_name(self):
        for enabled in (True, False):
            for paused in (True, False):
                for role in ("ask", "someoneelse"):
                    notes, checks = conversation([(0, "ask", "暂停邮件提醒" if paused else "/查"),
                        (100, "source", "请把展签送到银柜第六格。"),
                        (700, "ask", "这次只想听听“展签”那封信的正文。"),
                        (900, role, "是"), (1150, "ask", "只查一次来信 展签"),
                        (1300, "ask", "上面写的是哪一格？")], on=enabled)
                    self.assertFalse(any("银柜" in n.text for n in notes if n.at in (700,900,1300)))
                    self.assertIn("未读取正文", notes[-1].text)
                    self.assertEqual("已暂停" in notes[-1].text, paused)
                    self.assertEqual("银柜" in notes[-2].text, enabled)
                    self.assertEqual(sum(row[-1]=="read" for row in checks), int(enabled))
