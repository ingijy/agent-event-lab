"""A complete withdrawal and a resolvable target are both required."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest

from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.session import OwnerInput, Session


class ScopeTests(unittest.TestCase):
    def ask(self, *texts):
        box, calls, notes = LiveInbox(), [], []
        owner = OwnerInput(box)
        for n, text in enumerate(texts, 1):
            owner.post(n,text)
        box.close()
        def provider(job):
            n = job.events[0].seq
            calls.append(n)
            return Reply(f"完成 {n}", usage=(7,2))
        app = Session(box, receiver=lambda note: notes.append(note) is None)
        result = app.run(provider)
        self.assertEqual(app.usage()["total"], len(calls)*9)
        return [n.answer_to for n in notes if n.kind=="answer"], result, notes

    def test_type_and_target_are_separate(self):
        got, result, _ = self.ask("写一页准备事项", "慢算 15 * 8", "刚才的计算取消。")
        self.assertEqual((got,result["superseded"]),([1],1))
        for first, action in [("2.75 × 8.3","之前的计算不用回答了。"),
                              ("请计算储备，2排每排5块","把前面那道计算撤销吧"),
                              ("拟一封邮件","请撤回刚才的请求")]:
            with self.subTest(action=action):
                got, result, _ = self.ask(first, action)
                self.assertEqual((got, result.get("superseded")), ([],1))

    def test_reported_or_unrelated_text_is_not_permission(self):
        for first, text in (("写一段摘要", "刚才的计算取消。"),
                            ("翻译“22 * 5”", "刚才的计算取消。"),
                            ("定义乘法", "刚才的计算取消。"),
                            ("慢算 10 * 7", "刚才的计算不要取消。"),
                            ("13 / 2", "如果刚才的计算撤销，之后如何恢复？"),
                            ("-5 × 6", "怎么解释“刚才的计算取消”？"),
                            ("3 × 7", "刚才的计算取消了吗？")):
            with self.subTest(text=text, first=first):
                got, result, _ = self.ask(first, text)
                self.assertIn(1, got)
                self.assertNotIn("superseded", result)

    def test_pending_choice_can_resume_without_redo(self):
        box, notes, answer1, held = LiveInbox(), [], Event(), Event()
        a, b = OwnerInput(box, "a"), OwnerInput(box, "b")
        def receive(note):
            notes.append(note)
            if note.kind=="answer" and note.text=="a 3":
                held.set()
            return True
        def answer(job):
            e = job.events[0]
            if e.seq == 1:
                answer1.set()
            return Reply(f"{e.key} {e.seq}", usage=(1,1))
        a.post(1,"9 / 3")
        a.post(2,"3 * 7")
        a.post(3,"另一件事")
        a.post(4,"刚才的计算取消。")
        app=Session(box,receiver=receive)
        with ThreadPoolExecutor(1) as worker:
            run=worker.submit(app.run, answer)
            try:
                self.assertTrue(answer1.wait(2) and held.wait(2))
                self.assertEqual([n.text for n in notes if n.kind=="answer"], ["a 3"])
                b.post(1, "确认提问 1")
                a.post(5, "确认提问 2")
            finally:
                box.close()
            result=run.result(3)
        self.assertEqual([n.text for n in notes if n.kind=="answer"], ["a 3","a 1"])
        self.assertEqual((result["calls"],result["superseded"],app.usage()["total"]), (3,1,6))

    def test_ambiguous_withdrawal_is_reversible(self):
        base=("起草发言稿","写出替代方案","刚才的撤回吧。")
        got, result, notes = self.ask(*base)
        self.assertEqual((got,result["calls"],result["held"]),([],2,2))
        self.assertTrue(any("保留提问" in n.text and "确认提问" in n.text for n in notes))
        got, result, _ = self.ask(*base,"保留提问 1","保留提问 2")
        self.assertEqual((got,result["calls"]),([1,2],2))
        got, result, _ = self.ask(*base,"/撤 1")
        self.assertEqual((got,result["superseded"]),([2],1))
