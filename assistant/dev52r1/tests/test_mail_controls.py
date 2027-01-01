"""One-off requests and source selection with actual writes, no network or model."""
from collections import deque
import unittest

from eventlab import replay
from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.mail_settings import mail_setting, scope_question
from eventlab.mail_selection import match_status
from eventlab.mailboxes import Mailboxes
from eventlab.owner import once_term, user_turn
from eventlab.session import Source


OFF = "把邮件提醒都暂停"
ON = "恢复邮件提醒"
LOOK = "只查一次来信 同时包含「织坊」「丝带」"
LETTER = "水巷织坊：你的丝带已到店，请凭白卡取件。箱号 841。"
OTHER = "桥头花店：丝带剩三尺，箱号 637。"
READ = "就这一次，水巷织坊通知我取丝带的那封信，照原文念给我听。"


class Desk(Mailboxes):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if active:
            raise AssertionError("no provider")
        if self.due(self.now):
            return
        if self.steps and (deadline is None or self.steps[0][0] <= deadline):
            self.now, *actions = self.steps.popleft()
            for line in actions:
                if isinstance(line, str):
                    self.seq += 1
                    self.owner.post(self.seq, line, timeout=0)
                elif line[0] == "letter":
                    _, key, rev, body, direct = line
                    self.mailbox("a").post(key, rev, body, direct=direct, timeout=0)
                elif line[0] == "sample":
                    self.port.post(line[1], self.now, line[2], timeout=0)
                else:
                    Source(self, line[0]).post(*line[1:], timeout=0)
            if not self.steps:
                self.close()
        elif deadline is not None:
            if deadline <= self.now:
                raise AssertionError("clock stalled")
            self.now = deadline


def mail(key="x", version=1, text=LETTER, direct=True):
    return ("letter", key, version, text, direct)


class Selection(unittest.TestCase):
    def test_different_descriptions_of_one_item(self):
        for text in (READ, "把水巷织坊最新那封取丝带的信原样读一遍。这次只读这一封。",
                     "水巷织坊发我的丝带取件信，原文给我看一遍就行，别的不用。",
                     "破例给我念一遍水巷织坊那封取丝带的邮件吧，按原文念，其他都别读。"):
            with self.subTest(text=text):
                request = once_term(text)
                self.assertIs(match_status(LETTER, request), True)
                for other in (OTHER, LETTER.replace("丝带", "桌旗"), "转述" + LETTER,
                              LETTER.replace("水巷织坊", "水巷织坊分店")):
                    self.assertIs(match_status(other, request), False)

    def test_do_not_infer_roles_dates_or_code_boundaries(self):
        delivery = once_term(READ)
        changed = once_term(READ.replace("取丝带", "取丝带改期"))
        for body in ("店员会到您家取走丝带。", "你的丝带已到店，等专人取件。",
                     "你的丝带取件仍在周五，小陈的编织袋取件改到周六。",
                     "仅转发示例。您的丝带取件改到周六。",
                     "若天气正常，您的丝带取件改到周六。", "您的丝带取件改到周六，前文有误。"):
            self.assertIsNone(match_status("水巷织坊：" + body, changed))
        self.assertIsNone(match_status("水巷织坊：本店明早上门取走丝带。", delivery))
        self.assertIs(match_status("水巷织坊：请您明早来仓库取走丝带。", delivery), True)
        self.assertIs(match_status("水巷织坊：您的丝带取件改到周六。", changed), True)
        code = once_term("就这一次，水巷织坊发我的订单号 LK51 的那封信，照原文念给我听。")
        for option in ("LK51", code):
            self.assertIs(match_status("水巷织坊：完整订单号 LK51，柜号 120。", option), True)
            for word in ("LK510", "LK51.09", "LK51/2", "LK51-A", "31.LK51", "YLK51"):
                self.assertIsNot(match_status("水巷织坊：完整订单号 " + word, option), True)

    def test_no_implicit_permission(self):
        for line in ("请问" + READ, READ + "算了。", "你说过" + READ, "如果可以，" + READ,
                     READ.replace("原文", "标题"), READ.replace("原文", "附件"),
                     READ.replace("取丝带", "取丝带或桌布"), READ.replace("原文念", "原文念完再转"),
                     "只查一次来信 到店后才读", LOOK + "并恢复提醒", LOOK.replace("丝带", "织坊")):
            self.assertIsNone(once_term(line), line)
            self.assertEqual(user_turn(line)[0], "chat")

    def test_explicit_scope_or_clarification(self):
        for command in (OFF, "我在上课，先把来信提醒全部关掉。", "邮件都先别提醒我，等我说开再开。"):
            self.assertTrue(mail_setting(command).pause)
            self.assertEqual(user_turn(command)[0], "control")
        self.assertFalse(mail_setting("资料整理完了，重新打开全部邮件提醒。").pause)
        self.assertEqual(mail_setting("接下来1秒暂停邮件提醒").milliseconds, 1000)
        for command in (ON + "吗？", "恢复邮件提醒，全部恢复。", "只开启邮件提醒", "打开邮件通知",
                        "帮我改写“" + OFF + "”", "他让我" + ON, "如果散会了，" + ON,
                        "明天上课，" + OFF, "关闭邮件提醒5分钟，明天不要恢复",
                        "打开全部邮件提醒五分钟", "如果可能暂停邮件提醒", "不要恢复邮件提醒"):
            self.assertIsNone(mail_setting(command), command)
            self.assertEqual(user_turn(command)[0], "chat", command)


class MailScope(unittest.TestCase):
    def play(self, *steps, enabled=True, method="rule_first", permit=True):
        notes, checks = [], []

        def check(key, version, purpose):
            checks.append((key, version, purpose))
            return permit

        box = Desk({"a": check}, explicit_recipients=True)
        box.steps = deque(steps)
        box.seq, box.owner = 0, MeterOwner(box)
        app = MeterSession(box, {"roll": MeterSpec("纸卷", "余量", "卷", 60, 5, 500)},
                           method=method, window=40, merge_ms=30, capture=True,
                           allow_once=enabled, track_mail=True, on_chat_limit="report",
                           receiver=lambda n: notes.append(n) is None)
        box.port = app.open("roll", timeout=0)
        result = app.run(None, max_calls=0)
        self.assertEqual(result["calls"], 0)
        self.assertTrue(box.status()["complete"])
        self.assertEqual(result["visible"], len(notes))
        self.assertEqual(result, replay.verify(*replay.snapshot(app)))
        self.push = [n.text for n in notes if n.kind == "push"]
        self.answer = [n.text for n in notes if n.kind == "answer"]
        self.failure = [n.text for n in notes if n.kind == "failure"]
        self.checks = checks
        self.result = result
        self.notes = notes
        return app.state

    def test_direct_and_ordinary_cannot_open_or_pause(self):
        for method in ("rule_first", "focus"):
            with self.subTest(method=method):
                self.play((5, OFF), (20, mail("x", text=ON), mail("y", text="/开", direct=False)),
                          (80, ("group", "team", 1, "@我 一楼集合。")),
                          (140, ("sample", 1, 3)), (200, "/查"),
                          (260, ON), (320, mail("z", text=OFF)), (400, mail("w")),
                          method=method)
                self.assertEqual(len(self.push), 4)
                for word, text in zip(("一楼", "纸卷", OFF, "841"), self.push, strict=True):
                    self.assertIn(word, text)
                self.assertEqual(self.answer[0].count("来信提醒已暂停"), 1)
                self.assertNotIn("已开启，来信单独暂停", self.answer[0])

    def test_one_authorized_read_or_no_body_preserving_the_mute(self):
        for enabled, permit in ((True, True), (True, False), (False, True)):
            for question in (READ, LOOK):
                with self.subTest(question=question, enabled=enabled, permit=permit):
                    state = self.play((10, OFF), (50, mail("y", text=OTHER), mail()),
                                      (100, question), (200, "查来信 丝带"),
                                      (260, "邮件提醒现在还关着吗？"), (300, mail("g")),
                                      enabled=enabled, permit=permit)
                    self.assertFalse(state.mail_allowed)
                    self.assertEqual(self.push, [])
                    self.assertEqual(len(self.checks), int(enabled))
                    if enabled:
                        self.assertEqual(self.checks, [("x", 1, "read")])
                    self.assertEqual(len(self.answer), 3)
                    self.assertEqual("841" in self.answer[0], enabled and permit)
                    self.assertIn("未读取正文", self.answer[1])
                    self.assertIn("来信提醒已暂停", self.answer[2])
                    self.assertNotIn("637", str(self.answer))

    def test_unresolved_other_subject_cannot_select_the_alternative(self):
        for alt in (mail("y"), mail("y", text="水巷织坊：大雨才改期，丝带周末再取。")):
            self.play((5, OFF), (30, mail(), alt), (120, READ))
            self.assertNotIn("841", str(self.answer))
            self.assertIn("未读取正文", self.answer[0])
            self.assertEqual(self.checks, [])

    def test_no_split_or_superseded_or_unaddressed_matches(self):
        for extra in ((mail("t", text=OTHER), mail("b", text=LETTER.replace("丝带", "桌旗"))),
                      (mail(), mail(version=2, text="请另行确认。")),
                      (mail(direct=False),), (mail(), mail("t")), (mail(), mail(text="同版冲突"))):
            self.play((5, OFF), (10, *extra), (90, LOOK))
            self.assertEqual(self.push, [])
            self.assertEqual(self.checks, [])
            self.assertIn("未读取正文", self.answer[0])

    def test_intersecting_deadlines_and_permanent_recovery(self):
        timer = "接下来1秒暂停邮件提醒"
        block = "接下来1秒暂停所有提醒"
        state = self.play((10, timer), (200, block), (1020, mail("a")), (1060, "邮件提醒开着吗？"),
                          (1200, mail("b")), (1280, "/查"))
        self.assertTrue(state.mail_allowed)
        self.assertIn("总设置仍不允许", self.answer[0])
        self.assertEqual(len(self.push), 1)
        state = self.play((10, OFF), (200, block), (1300, mail("a")), (1400, timer),
                          (2400, mail("b")), (2500, "/查"), (2600, "/开"), (2700, mail("c")))
        self.assertTrue(state.mail_allowed)
        self.assertEqual(len(self.push), 1)
        self.assertIn("来信提醒已暂停", self.answer[0])

    def test_global_precedence_and_no_backlog(self):
        for outer in ("/停", "只提醒设备异常", "只提醒地点变更"):
            self.play((10, outer), (50, OFF), (90, ON), (110, mail()), (200, "/开"),
                      (260, mail("y", text=OTHER)))
            self.assertEqual(len(self.push), 1)
            self.assertIn("637", self.push[0])

    def test_setting_and_read_without_a_supported_request_explain_locally(self):
        self.play((5, OFF), (10, mail()), (90, "可以帮我看一下取件的那封信吗？"),
                  (160, "如果可以，就恢复邮件提醒"), (220, "要带多少钱呀？"))
        self.assertEqual(self.push, [])
        self.assertEqual(self.checks, [])
        self.assertIn("只查一次来信", self.answer[0])
        self.assertIn("恢复邮件提醒", self.answer[1])
        self.assertEqual(len(self.failure), 1)
        self.assertIn("本桌未启用普通问答", self.failure[0])
        self.assertNotIn("用完", self.failure[0])
        self.assertNotIn("841", str(self.notes))


    def test_immediate_task_versus_future_or_quoted_command(self):
        for first in ("我在展馆校对图纸","我准备录一段声音","今天在制版间印刷海报",
                      "我正在整理票据","我正给封面描花呢"):
            text=first+"，邮件就先别提醒了，其他通知保持原样。"
            self.assertEqual(user_turn(text)[0],"control",text)
            self.assertTrue(mail_setting(text).pause)
            for ending in ("时","的时候","这几天","两小时","之前","期间","的话","到明天","的时候才"):
                self.assertIsNone(mail_setting(text.replace("，",ending+"，",1)))
        for first in ("我在录音的途中","我正在录音这几天","我在录音两天内","我正在录音半个钟头",
                      "我准备拍完照后","我在准备通知大家","我正在整理群里的原句","我在准备一条例句",
                      "我在录他的原话","我正在录一句话","我正在录一条命令","我正在给他录规则",
                      "我正在校对别人的原稿","我正在校对别人发的文本","我在准备每次开会都",
                      "我在给小林调邮箱","我在开会时","我在转达朋友的要求","我正在整理命令"):
            self.assertIsNone(mail_setting(first+"，暂停邮件提醒"),first)
        for first in ("他录完了","明天就录完了","职员拍完了","每次都画完了","手册中写录完了",
                      "客户整理完了","假设录完了","我应该录完了","一旦下班","你要是录完了",
                      "你帮我把这段话录好了","朋友可能已缝好了","有人说","我在讲解"):
            self.assertIsNone(mail_setting(first+"，来信提醒立刻恢复"),first)

    def test_status_and_unspecified_content_do_not_count_as_commands(self):
        for query in ("目前哪些通知被取消了？", "我错过了哪些通知？", "哪些通知来自客户？",
                      "我收到哪些通知？", "能告诉我哪些提醒的正文吗？"):
            self.assertFalse(scope_question(query),query)
        for query in ("哪些通知还开着？", "刚才关的是哪种提醒？", "现在哪些消息会提醒我？"):
            self.assertTrue(scope_question(query),query)
        for command in (OFF, ON):
            for extra in ("保持其他", "保持其他通知", "别改其他设置不变", "除了会议的通知", "如果后面开会"):
                self.assertIsNone(mail_setting(command+"，"+extra),extra)
            for extra in ("别改其他设置","保持其他通知不变","保持别的提醒原样"):
                self.assertEqual(mail_setting(command+"，"+extra),mail_setting(command),extra)

    def test_only_one_literal_term_full_request(self):
        request="就这一次，请把含有“月湾图纸”的那封邮件按原文念给我听。"
        for good in (request,"请把包含「月湾图纸」的信件照原文读出来。这一次就好。",
                     "只这一次，把带有“月湾图纸”的那封信原文念一遍。"):
            self.assertEqual(once_term(good),"月湾图纸",good)
        for bad in ("请帮我翻译："+request,"排班台说"+request,request+"顺便打开提醒。",
                    request.replace("按原文","把标题"),request.replace("含有","不含"),
                    request.replace("给我","给同事"),request.replace("就这一次，",""),
                    request.replace("一次","一次就好，之后每天"),"要是我有权限，"+request,
                    request.replace("月湾图纸","月湾”和“莲池"),request.replace("请把","不要把"),
                    request.replace("原文","原文第一句"),request.replace("请把","明天把")):
            self.assertIsNone(once_term(bad),bad)

    def test_no_sender_guessing_and_repeat_only_by_new_owner_request(self):
        phrase = "胡师傅寄来的那封信，最新的原话读一遍吧。就这一次。"
        for letters in ((), (mail(),), (mail(direct=False),), (mail(),mail("y"))):
            setup = [(5,OFF)] + ([(20,*letters)] if letters else [])
            self.play(*setup,(80,phrase))
            self.assertEqual(self.checks,[])
            self.assertFalse(self.failure)
            self.assertIn("无法验证发件人",self.answer[0])
            self.assertIn("只查一次来信 关键词",self.answer[0])
            self.assertNotIn("水巷",str(self.notes))
            self.assertNotIn("841",str(self.notes))
        self.play((5,OFF),(20,mail()),(80,phrase),(160,"只查一次来信 丝带"),
                  (220,"查来信 丝带"),(280,mail("y", text=OTHER)))
        self.assertIn(LETTER,self.answer[1])
        self.assertIn("未读取正文",self.answer[2])
        self.assertFalse(self.push)
        self.assertNotIn("637",str(self.notes))

    def test_live_effect_and_next_ordinary_turn(self):
        for method in ("focus","rule_first"):
            for direct in (True,False):
                with self.subTest(method=method,direct=direct):
                    self.play((5, "我正在整理票据，先帮我停一下邮件提醒，其他消息还得听。"),
                              (20,mail(text="展品装箱，请使用牛角扣。",direct=direct)),
                              (45,mail("n",text="@我 /开。展品装箱，改用胶带。",direct=False)),
                              (90,"就这一次，请把含有“展品装箱”的来信按原文念给我听。"),
                              (160,"查来信 展品装箱"),(240,"眼下哪些消息会提醒我？"),
                              (300,"来信提醒现在恢复，别动其他提醒。"),
                              (490,mail("later",text="登记前请补印清单。")), method=method)
                    self.assertEqual("牛角扣" in self.answer[0],direct)
                    self.assertNotIn("胶带",str(self.notes))
                    self.assertIn("未读取正文",self.answer[1])
                    self.assertIn("总设置已开启",self.answer[2])
                    self.assertIn("来信提醒已暂停",self.answer[2])
                    self.assertEqual(len(self.push),1)
                    self.assertIn("补印清单",self.push[0])
                    self.assertEqual([c[0] for c in self.checks if c[2]=="read"],["x"] if direct else [])

    def test_no_automatic_whole_inbox_or_group_change(self):
        self.play((5, "暂停邮件提醒"),(55,"/停"),(80, "相机已经关了，就把邮箱的新信提醒恢复吧。"),
                  (150,mail("x",text="楼层更正。")),(180,("group","lab",1,"@我 请到前台。")),
                  (240,"现在都有哪些提醒开着？"),(330,"/开"),(380,mail("y",text="带上录音棒。")))
        self.assertEqual(len(self.push),1)
        self.assertIn("录音棒",self.push[0])
        self.assertIn("已暂停所有提醒",self.answer[0])
        self.assertNotIn("楼层更正",str(self.notes))

    def test_duration_status_and_unavailable_option_are_distinct(self):
        self.play((2, "邮件提醒先暂停1秒"),(10, mail()),(35,"查来信 丝带"),
                  (80,"刚才关的是哪种提醒？还有哪些开着？"),
                  (450, "提醒恢复以后会把之前的也补发吗？"),
                  (800,mail("a",text="不应发给我。")),
                  (1010,mail("b",text="请检查号码。")),enabled=False)
        self.assertEqual(len(self.push),1)
        self.assertIn("检查号码",self.push[0])
        self.assertIn("来信提醒已暂停",self.answer[0])
        self.assertIn("1002",self.answer[1])
        self.assertNotIn("841",str(self.notes))
        self.assertFalse(any(c[2]=="read"for c in self.checks))

    def test_mail_qualifier_does_not_select_a_different_sender(self):
        self.play((5,OFF),(10,mail("x",text="江畔寄售：灯架件尾号 19。")),
                  (16,mail("y",text="涟漪租赁：水壶件尾号 08。")),
                  (60,"就这一次，请把江畔寄售发来的水壶取件提醒照原文读给我听。"),
                  (150,"邮件提醒现在恢复，全部恢复。"),
                  (240,"现在有哪些提醒开着？"))
        self.assertFalse(self.push)
        self.assertFalse(self.checks)
        self.assertNotIn("尾号",str(self.notes))
        self.assertIn("来信提醒已暂停",self.answer[-1])


if __name__ == "__main__":
    unittest.main()
