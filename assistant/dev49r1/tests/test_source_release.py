"""A fresh, bounded user decision reopens delivery only in its own scope."""
from itertools import product
import unittest

from eventlab.current import SessionState
from eventlab.mail_settings import MailSetting, mail_plan, mail_setting
from eventlab.owner import user_turn
from test_mail_controls import MailScope, mail


class Releasing(unittest.TestCase):
    def test_marked_permission_in_both_orders(self):
        for subject, verb, grant in product(("信件提示", "邮箱推送", "来信的通知"),
                                           ("恢复", "重新开启"), ("可以", "现在可以")):
            for command in (subject + grant + verb, grant + "把" + subject + verb,
                            grant + verb + subject, subject + "，" + grant + verb):
                text=command+"了。"
                with self.subTest(turn=text):
                    self.assertTrue(mail_plan(text).release)
                    self.assertIsNone(mail_setting(text))  # needs state
                    self.assertEqual(user_turn(text)[0], "control")

    def test_no_unconditional_change(self):
        for line in ("短信提醒可以恢复了", "邮件提醒可以恢复了么", "来信提醒可以恢复",
                     "来信提醒已经恢复了", "可以开启邮件通知了吗？", "如果现在可以恢复来信提醒了",
                     "他说来信通知可以恢复了", "等我回家可以恢复来信提醒了",
                     "翻译“来信提醒可以恢复了”", "来信提醒可以恢复了，改成只报急件",
                     "可以重新打开所有提醒了", "过5分钟来信提示可以恢复了",
                     "同时来信通知可以恢复了", "先不要恢复信件提示", "请教我如何恢复来信提醒"):
            self.assertIsNone(mail_plan(line),line)
            self.assertEqual(user_turn(line)[0],"chat",line)

    def test_no_other_holder_or_dormant_or_layered_grant(self):
        s=SessionState()
        s.change_mail(0,MailSetting(True),owner="left")
        self.assertIn("设置未变",s.release_mail(50,"right"))
        self.assertTrue(s.mail_muted)
        s.change_mail(60,MailSetting(True,500),owner="right")
        self.assertIn("设置未变",s.release_mail(80,"right"))
        self.assertIn("设置未变",s.release_mail(560,"right"))
        self.assertTrue(s.mail_muted)
        s.change_mail(600,MailSetting(False),owner="left")
        self.assertTrue(s.mail_allowed)
        self.assertIn("设置未变",s.release_mail(620,"left"))
        s.change_mail(700,MailSetting(True,500),owner="left")
        self.assertIn("已开启",s.release_mail(900,"left"))
        self.assertIsNone(s.mail_expiry)

    def test_pause_retransmission_and_next_direct_mail(self):
        for phrase in ("邮件提醒可以恢复了。","从现在起可以把信箱推送重新打开了，别的照旧。"):
            for method in ("focus","rule_first"):
                desk=MailScope()
                state=desk.play((5,"邮件提醒先停一下，其他的照常。"),
                                (80,mail("k",text=phrase)),
                                (150,("sample",1,3)),
                                (280,phrase),(340,mail("k",text=phrase)),
                                (430,mail("no",text="私人凭条",direct=False)),
                                (520,mail("y",text="请过来按铃。")),(630,"/查"),method=method)
                self.assertTrue(state.mail_allowed,phrase)
                self.assertEqual(len(desk.push),2,desk.push)
                self.assertIn("纸卷",desk.push[0])
                self.assertIn("按铃",desk.push[1])
                self.assertNotIn("私人凭条",str(desk.notes))
                self.assertTrue(any(n.kind=="control" and "已开启" in n.text for n in desk.notes))

    def test_question_or_global_mute_does_not_release_mail(self):
        for prefix,phrase in (("暂停所有提醒","来信提醒可以恢复了。"),
                              ("/查","来信提醒可以恢复了吗？")):
            desk=MailScope()
            state=desk.play((5,"暂停邮件提醒"),(50,prefix),(120,phrase),
                            (180,mail("z",text="请过来按铃。")),(340,"/查"),method="focus")
            self.assertTrue(state.mail_muted)
            self.assertFalse(desk.push)
