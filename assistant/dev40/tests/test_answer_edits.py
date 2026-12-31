"""Offline live-session tests, using only the public SDK and a controlled provider."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
from queue import Queue
from threading import Event
import unittest

from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.session import OwnerInput, QuestionNotice, ReplyMessage, Session


A = "为夜游甲队拟集合通知。周三十九点在北塔广场，领队苏禾。"
B = "为夜游乙队拟集合通知。周五二十点在南塔广场，领队叶乔。"
DELTA = "集合地点用南塔广场，时间提前一小时，领队和日期不变。"
SAMPLES = {
    A: ("甲队周三十九点北塔广场集合，苏禾带队。", "甲队周三十八点南塔广场集合，苏禾带队。"),
    B: ("乙队周五二十点南塔广场集合，叶乔带队。", "乙队周五十九点南塔广场集合，叶乔带队。"),
}


class Trial:
    def __init__(self, enabled=True, block=None):
        self.notes, self.calls, self.waiting = [], [], Queue()
        self.block, self.started, self.release = block, Event(), Event()
        self.action = "EDIT"
        self.box = LiveInbox()
        self.owner = OwnerInput(self.box, "desk")
        self.app = Session(self.box, conversation=enabled, slots=1, receiver=self.write,
                           allow_once=True, on_chat_limit="report")

    def write(self, note):
        self.notes.append(asdict(note))
        if note.kind != "chat" and note.label != "提示":
            self.waiting.put(note)
        return True

    def respond(self, job):
        messages = job.messages()
        user = messages[-1]["content"]
        context = [m["content"] for m in messages[:-1] if m["role"] != "system"]
        text = SAMPLES.get(user, (user,))[0]
        if user == "长答":
            text = "树" * 600
        action = "NEW"
        if user == DELTA or user == "把通知改得简明一些。":
            action = self.action
            text = SAMPLES[context[0]][1] if context and context[0] in SAMPLES else "无对应前文"
        if getattr(job, "intent_only", False):
            text = json.dumps(dict(action=action, text=text), ensure_ascii=False)
        self.calls.append(dict(messages=messages, reply=text))
        if self.block == user:
            self.started.set()
            if not self.release.wait(5):
                raise TimeoutError("test provider")
        return Reply(text, finish_reason="stop")

    def __enter__(self):
        self.pool = ThreadPoolExecutor(1)
        self.run = self.pool.submit(self.app.run, self.respond, max_calls=20)
        return self

    def __exit__(self, *exc):
        self.release.set()
        self.box.close()
        self.pool.shutdown()
        self.result = self.run.result()

    def next(self):
        return self.waiting.get(timeout=3)

    def post(self, n, text):
        self.owner.post(n, text)
        return self.next()


class AnswerTest(unittest.TestCase):
    def rejected(self, t, seq, target, text=DELTA, owner=None):
        count = len(t.calls)
        (owner or t.owner).edit_answer(seq, target, text)
        note = t.next()
        self.assertIsInstance(note, QuestionNotice)
        self.assertEqual((note.label, note.answer_to, note.choices), ("未更改", seq, ()))
        self.assertEqual(len(t.calls), count)

    def accepted(self, t, seq, target, question, owner=None):
        (owner or t.owner).edit_answer(seq, target, DELTA)
        change, reply = t.next(), t.next()
        self.assertIsInstance(change, QuestionNotice)
        self.assertEqual((change.label, change.answer_to, change.targets), ("更正", seq, (target,)))
        self.assertIsInstance(reply, ReplyMessage)
        self.assertEqual((reply.owner_key, change.owner_key), ((owner or t.owner).key,)*2)
        self.assertNotIn((owner or t.owner).key, reply.linked_line())
        self.assertEqual((reply.answer_to, reply.text), (seq, SAMPLES[question][1]))
        self.assertEqual([m["content"] for m in t.calls[-1]["messages"][1:]],
                         [question, SAMPLES[question][0], DELTA])

    def test_two_selected_answers_with_alerts_paused(self):
        for target, question, other in ((1, A, B), (2, B, A)):
            with self.subTest(target=target), Trial() as t:
                self.assertEqual(t.post(1, A).answer_to, 1)
                self.assertEqual(t.post(2, B).answer_to, 2)
                self.assertIn("暂停", t.post(3, "/停").text)
                self.accepted(t, 4, target, question)
                self.rejected(t, 5, target)
                self.accepted(t, 6, 3 - target, other)
                self.assertIn("暂停", t.post(7, "/查").text)
                self.assertEqual(len(t.calls), 4)

    def test_disabled(self):
        with Trial(enabled=False) as t:
            t.post(1, A)
            self.rejected(t, 2, 1)
            self.assertEqual(t.post(3, B).answer_to, 3)

    def test_other_port_and_same_numbers(self):
        with Trial() as t:
            t.post(1, A)
            other = OwnerInput(t.box, "other")
            self.rejected(t, 2, 1, owner=other)
            other.post(3, B)
            self.assertEqual(t.next().answer_to, 3)
            t.post(3, A)
            self.accepted(t, 4, 3, B, owner=other)
            self.accepted(t, 4, 3, A)

    def test_cancel_and_clear(self):
        with Trial() as t:
            t.post(1, A)
            t.owner.cancel(2, 1)
            self.assertIn("作废", t.next().text)
            self.rejected(t, 3, 1)
            t.post(4, B)
            self.assertEqual(t.post(5, "清空对话").label, "对话已清空")
            self.rejected(t, 6, 4)

    def test_control_text_never_executes(self):
        with Trial() as t:
            t.post(1, A)
            for seq, text in enumerate(("/停", "/查", "清空对话", "/撤 1", "接着改 2 1",
                                        "只查一次来信 F1", "查设备 相纸", "关注 构建流「图册」"), 2):
                self.rejected(t, seq, 1, text)
            self.accepted(t, 10, 1, A)
            self.assertNotIn("暂停所有提醒", t.post(11, "/查").text)

    def test_history_window(self):
        with Trial() as t:
            for n, q in enumerate((A, B, "松林", "瀑布", "峡谷"), 1):
                self.assertEqual(t.post(n, q).answer_to, n)
            self.rejected(t, 6, 1)
            self.accepted(t, 7, 2, B)

    def test_invalidated_answer(self):
        with Trial() as t:
            t.post(1, A)
            t.post(2, B)
            self.assertIn(A, [m["content"] for m in t.calls[-1]["messages"]])
            t.owner.cancel(3, 1)
            self.assertIn("作废", t.next().text)
            self.rejected(t, 4, 2)
            t.owner.cancel(5, 2)
            self.assertIn("提问 2 已作废", t.next().text)

    def test_oversize_question_or_answer(self):
        for text in ("林" * 600, "长答"):
            with self.subTest(case=text[:2]), Trial() as t:
                self.assertEqual(t.post(1, text).answer_to, 1)
                self.rejected(t, 2, 1)

    def test_ambiguous_withdrawal_pauses_the_target(self):
        with Trial() as t:
            t.post(1, A)
            t.post(2, B)
            self.assertEqual(t.post(3, "刚才那个撤回").label, "待确认")
            self.rejected(t, 4, 1)
            self.assertEqual(t.post(5, "保留提问 1").label, "保留提问")
            self.accepted(t, 6, 1, A)

    def test_two_clicks_on_the_same_target(self):
        with Trial(block=DELTA) as t:
            t.post(1, A)
            t.owner.edit_answer(2, 1, DELTA)
            self.assertTrue(t.started.wait(3))
            self.rejected(t, 3, 1)
            t.release.set()
            self.assertEqual(t.next().targets, (1,))
            self.assertEqual(t.next().answer_to, 2)

    def test_not_yet_delivered(self):
        with Trial(block=A) as t:
            t.owner.post(1, A)
            self.assertTrue(t.started.wait(3))
            self.rejected(t, 2, 1)
            t.release.set()
            self.assertEqual(t.next().answer_to, 1)

    def test_withdraw_pending_edit(self):
        for clear in (False, True):
            with self.subTest(clear=clear), Trial(block=DELTA) as t:
                t.post(1, A)
                t.owner.edit_answer(2, 1, DELTA)
                self.assertTrue(t.started.wait(3))
                if clear:
                    self.assertEqual(t.post(3, "清空对话").label, "对话已清空")
                else:
                    t.owner.cancel(3, 1)
                    self.assertEqual(t.next().label, "上下文已失效")
                    self.assertIn("作废", t.next().text)
                t.release.set()
                self.assertEqual(t.post(4, B).answer_to, 4)
                self.assertEqual(len(t.calls[-1]["messages"]), 2)
                self.assertFalse(any(n.get("answer_to") == 2 and n["kind"] == "answer" for n in t.notes))
            self.assertEqual(t.result["calls"], 3)

    def test_keyboard_selects_the_actual_receipt(self):
        with Trial() as t:
            note = t.post(1, A)
            self.assertEqual((note.owner_key,note.answer_to),(t.owner.key,1))
            for text in ("改答 1", "改答 01 内容", "改答 -1 内容", "改答 2 内容"):
                with self.assertRaises(ValueError):
                    t.owner.edit_line(2,text)
            t.owner.edit_line(2, "改答 1 把通知改得简明一些。")
            self.assertEqual(t.next().targets,(1,))
            self.assertEqual(t.next().answer_to,2)
            self.assertEqual(t.calls[-1]["messages"][-1]["content"],"把通知改得简明一些。")

    def test_no_reinterpretation(self):
        with Trial() as t:
            t.post(1, A)
            for seq, action in enumerate(("ASK", "NEW"), 2):
                t.action = action
                t.owner.edit_answer(seq, 1, DELTA)
                note = t.next()
                self.assertEqual((note.label, note.choices), ("未更改", ()))
            t.action = "EDIT"
            self.accepted(t, 4, 1, A)


if __name__ == "__main__":
    unittest.main(verbosity=2)
