"""Role, actual personal delivery and source revisions must agree."""
import unittest

from eventlab.focus import intent
from test_personal_routes import start


class ReceiptRole(unittest.TestCase):
    def test_who_still_acts(self):
        for closed in ("昨天你让我核对的记录，我已经核对完了。",
                       "你提到的漏洞我已修好。", "昨晚您交办的事，已经由同事办理。",
                       "指标我已核对完，给您留底。", "我替你办妥了。"):
            self.assertEqual(intent(closed), "done", closed)
            for claimed in ("另一份待你签字。", "仍有故障。", "请你再检查一遍。",
                            "另一边有人正等您。", "物资已用完，能否补上？"):
                with self.subTest(before=closed, remains=claimed):
                    self.assertEqual(intent(closed+claimed), "possible_action")
                    self.assertEqual(intent(claimed+closed), "possible_action")

    def test_reply_disclaimer_does_not_cover_an_urgent_or_new_fact(self):
        for text in ("警报已由别人办结，无需回复。", "已由他人办结，门开了，无需回复。",
                     "你托我办的事，旧单已办妥。", "轮到你了，收据我已弄好。",
                     "你上次让我核实的那一份，今天重新交给你。", "我已完成记录，仍然需要您到场。"):
            self.assertEqual(intent(text), "possible_action", text)

    def test_earlier_delivery_matters_to_a_completed_revision(self):
        box, _, me, mail, receipts, play = start("focus")
        report = "我替你办妥了。"
        sent = play((1, lambda: mail.post("a", 1, report, direct=True)),
                    (90, lambda: mail.post("b", 1, "等你给个答复。", direct=True)),
                    (190, lambda: mail.post("b", 2, report, direct=True)),
                    (300, lambda: me.post(1, "直送邮件都提醒我")),
                    (340, lambda: mail.post("c", 1, report, direct=True)))
        self.assertEqual(len(sent), 3)
        self.assertIn("答复", sent[0])
        self.assertEqual(sum(report in text for text in sent), 2)
        self.assertEqual(len({n.reference for n in receipts if n.kind=="push"}), 3)
