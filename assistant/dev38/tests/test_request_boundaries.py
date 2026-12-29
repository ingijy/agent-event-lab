"""Grammatical boundaries must not change who owns a change."""
import unittest
from eventlab.questions import parse_edit
from eventlab.owner import user_turn
from eventlab.session import OwnerInput, Session
from eventlab.ingress import LiveInbox
from eventlab.model import Reply


class Boundaries(unittest.TestCase):
    def test_separators_around_reference_do_not_change_target(self):
        for prefix in ("", "把", "请将"):
            for gap in ("", "  ", "\u3000", "\u00a0"):
                with self.subTest(prefix=prefix, gap=gap):
                    _, text=user_turn(f"{prefix}提问{gap}14{gap}不用答了。")
                    self.assertEqual(parse_edit(text).seq,14)
                    _, text=user_turn(f"{prefix}提问{gap}14{gap}作废，改写发言稿！")
                    edit=parse_edit(text)
                    self.assertEqual((edit.seq,edit.replacement),(14,"写发言稿"))

    def test_reference_is_an_atom(self):
        for text in ("提问 1 4 作废。","有人转述：提问 14 作废。","‘提问 14 作废’是什么意思？",
                     "如果能成功，提问 14 作废。","提问 14 作废，可以吗？"):
            edit=parse_edit(text)
            self.assertTrue(edit is None or edit.unclear,text)
        self.assertEqual(user_turn("给我写两句  开场白")[1],"给我写两句  开场白")
        for char in ("\t","\n","\r","\u200b","\u202e"):
            with self.assertRaises(ValueError):user_turn(f"提问 14{char}作废。")

    def test_nested_command_never_reaches_a_provider(self):
        for phrase in ("查看设备关注","/开","查来信 投影","暂停所有提醒"):
            box=LiveInbox()
            owner=OwnerInput(box)
            owner.post(1,"整理句子。")
            owner.post(2,"提问 1  作废，改为"+phrase)
            box.close()
            notes=[]
            calls=[]
            app=Session(box,receiver=lambda n:notes.append(n) or True)
            def answer(job):
                calls.append(job.events[0].value)
                return Reply("只答原问。",finish_reason="stop")
            app.run(answer)
            self.assertEqual(calls,["整理句子。"])
            self.assertTrue(any(n.label=="待确认" for n in notes))

    def test_numbered_mail_is_not_a_body_search(self):
        from eventlab.recovery import RecoveryState
        desk=RecoveryState()
        for text in ("查来信 R4","查看来信 R4","回查来信 R4"):
            self.assertEqual(desk.intent(text),desk.intent("回查来信 R4"))
        self.assertNotEqual(desk.intent("查来信 R4中文"),desk.intent("回查来信 R4"))
