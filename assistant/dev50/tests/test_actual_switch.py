"""Personal control, a read-only writer and what is actually delivered."""
from unittest import TestCase

from eventlab.domain import parse_rule
from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.session import OwnerInput, Session, Source


class SpokenTurns(TestCase):
    def test_scope_and_situation_are_both_required(self):
        pairs = (
            ("现在就把所有提醒重新打开。", "现在可别把所有提醒重新打开。", True),
            ("立刻，请先停掉每一种提醒。", "我在读台词，请先停掉每一种提醒。", False),
            ("算了，提醒全关吧。", "我在整理文件期间，提醒全关吧。", False),
            ("我刚下课，请把所有提醒都打开。", "我刚下课，把所有提醒都打开了。", True),
            ("我忙完啦，提醒都开回来吧。", "等这场会开完了，提醒都开回来吧。", True),
            ("各种提醒照常发吧。", "各种提醒照常发吧。等等。", True),
        )
        for words, changed, on in pairs:
            name = "恢复全部提醒" if on else "暂停所有提醒"
            for q, expected in ((words, name), (changed, None)):
                with self.subTest(q=q):
                    self.assertEqual(parse_rule(q), (expected, None) if expected else None)
                    box = LiveInbox()
                    owner = OwnerInput(box)
                    if on:
                        owner.post(1, "/停")
                    owner.post(2, q)
                    owner.post(3, "/查")
                    Source(box, "inbox").post("poster", 1, "@我 请收样片")
                    box.close()
                    notes = []
                    report = Session(box, receiver=lambda note: notes.append(note) is None).run(
                        lambda job: Reply("未办理"), max_calls=1)
                    self.assertEqual(report["calls"], int(not expected))
                    self.assertEqual(report["alerts"], int(on == bool(expected)))
                    self.assertEqual(sum(n.kind == "control" for n in notes), int(on) + int(bool(expected)))
                    truth = "没有暂停" if on == bool(expected) else "已暂停"
                    self.assertTrue(any(n.kind == "answer" and truth in n.text for n in notes))

    def test_context_does_not_silently_authorize_an_action(self):
        for text in ("待孩子睡着了，请暂停所有提醒", "只要我到家了，请恢复全部提醒",
                     "我在调整妈妈的手机，请暂停所有提醒", "我在替同事传达请求，请恢复全部提醒",
                     "我正在照抄客户的留言，请暂停所有提醒", "我在录课，所有提醒都给我暂停一下"):
            with self.subTest(text=text):
                notes, box = [], LiveInbox()
                self.assertIsNone(parse_rule(text))
                owner = OwnerInput(box)
                self.assertEqual(owner.post(1, text).source, "chat")
                box.close()
                Session(box, receiver=lambda m: notes.append(m) is None).run(
                    lambda job: Reply("无法确认"), max_calls=1)
                hint, = [n.text for n in notes if n.kind == "notice"]
                self.assertIn("未改设置", hint)
                self.assertIn("/停", hint)
                self.assertIn("/开", hint)
                self.assertFalse(any(n.kind == "control" for n in notes))

    def test_command_cannot_be_moved_into_a_condition(self):
        for command in ("现在就把所有提醒重新打开", "提醒全关吧", "帮我停掉每一种提醒"):
            self.assertIsNotNone(parse_rule(command))
            for template in ("我在想，{}", "如果我在排队，{}", "我在出差过程中，{}",
                             "我在演练，{}", "我刚听人说，{}", "等我吃完饭了，{}",
                             "我正在写信，{}", "明天我下班了，{}", "我在开会，{}，客户除外",
                             "我在给你举例，{}", "翻译{}", "接下来0分钟，{}", "我在复述，{}"):
                with self.subTest(wrap=template, action=command):
                    self.assertIsNone(parse_rule(template.format(command)))

    def test_safe_output_remains_useful(self):
        cases = (
            ("所有消息都先别弹了", "已暂停所有提醒。", False),
            ("所有消息都先别弹了", "行，现在不会再弹消息了。", False),
            ("演出结束了，消息可以照常发给我了。", "已恢复全部提醒。", False),
            ("把已暂停所有提醒写一遍", "已暂停所有提醒。", True),
            ("给部门写一句提醒标语", "已经暂停全部提醒。", True),
            ("恢复的反义词是什么？", "暂停", True),
            ("帮我翻译“暂停所有提醒”", "Pause all reminders.", True),
        )
        for q, answer, exact in cases:
            with self.subTest(q=q):
                notes, box = [], LiveInbox()
                OwnerInput(box).post(1, q)
                box.close()
                result = Session(box, receiver=lambda m: notes.append(m) is None).run(
                    lambda job: Reply(answer), max_calls=1)
                actual, = [n for n in notes if n.kind == "answer"]
                self.assertEqual(actual.label, "只读答复")
                self.assertEqual(result["calls"], 1)
                self.assertNotIn("control", result["by_kind"])
                if exact:
                    self.assertEqual(actual.text, answer)
                else:
                    self.assertNotIn(answer, actual.text)
                    self.assertIn("/查", actual.text)
