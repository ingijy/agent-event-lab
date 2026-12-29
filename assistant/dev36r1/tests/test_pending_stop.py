"""A possible interruption neither changes a business item nor guesses which task to discard."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest

from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.session import OwnerInput, Session


def play(turns, *, conversation=False, slots=1, after=None):
    notes = []
    box = LiveInbox()
    for i,text in enumerate(turns, 1):
        key, value = text if type(text) is tuple else ("owner", text)
        OwnerInput(box, key).post(i, value)
    pending = [after] if after is not None else []
    if not pending:
        box.close()

    def receive(n):
        notes.append(n)
        if pending and n.kind != "chat" and n.admitted >= len(turns):
            if n.label != "待确认" or "确认提问" not in n.text:
                raise AssertionError(n)
            OwnerInput(box, "owner").post(len(turns) + 1, pending.pop())
            box.close()
        return True

    app = Session(box, conversation=conversation, slots=slots, receiver=receive)
    report = app.run(lambda job: Reply("已完成", usage=(5,1)))
    return report, [x.answer_to for x in notes if x.kind=="answer" and hasattr(x,"answer_to")], notes


class ScopedPending(unittest.TestCase):
    def test_stop_requires_a_choice(self):
        for slots in (1,2):
            for on in (True,False):
                for command in ("先不用算啦，撤回吧。","撤销吧","不用回答了","不用再编排了，作废。"):
                    with self.subTest(slots=slots,on=on,command=command):
                        result, answers, notes = play(["慢算 14 * 9", command], conversation=on, slots=slots)
                        self.assertEqual((answers,result["held"],result["calls"]),([],1,1))
                        self.assertNotIn("superseded", result)
                        self.assertTrue(any(n.label=="待确认" and "暂存" in n.text for n in notes))
                        result, answers, _ = play(["拟一封邀请函",command,"确认提问 1"], conversation=on,slots=slots)
                        self.assertEqual((answers, result["held"], result["calls"]), ([],1,1))
                        self.assertNotIn("superseded", result)
                        result, answers, _ = play(["拟一封邀请函", command], after="确认提问 1",
                                                  conversation=on, slots=slots)
                        self.assertEqual((answers,result["superseded"],result["calls"]),([],1,0))

    def test_confirm_or_release_only_on_this_port(self):
        result, answers, _ = play(["规划骑行路线","起草通知","撤回吧","确认提问 2"])
        self.assertEqual((answers, result["held"], result["calls"]), ([], 2, 2))
        self.assertNotIn("superseded", result)
        result, answers, _ = play(["规划骑行路线","起草通知","撤回吧"], after="确认提问 2")
        self.assertEqual((answers,result["calls"]),([1],1))
        result, answers, _ = play(["起草年报",("other","撤回吧")])
        self.assertEqual((answers,result["calls"]),([1],1))
        result, answers, _ = play(["拟一则说明","取消吧",("other","确认提问 1"),"保留提问 1"])
        self.assertEqual((answers,result["calls"]),([1],1))

    def test_separate_business_and_quoted_instruction(self):
        for text in ("请帮我撤回订单。","有人说，撤回吧。","如何撤回？","如果下雨，取消吧。","请把“撤回吧”译成法语。"):
            with self.subTest(text=text):
                result, answers, _ = play(["说明会怎么签到", text])
                self.assertEqual(answers,[1,2])
                self.assertNotIn("held", result)

    def test_during_generation(self):
        for choice in ("保留提问 1", "确认提问 1"):
            started, ready, release = Event(), Event(), Event()
            notes = []
            box = LiveInbox()
            owner = OwnerInput(box)
            def model(job):
                started.set()
                if not release.wait(4):
                    raise TimeoutError
                return Reply("126", usage=(3,1))
            def write(note):
                notes.append(note)
                if note.label=="待确认":
                    ready.set()
                return True
            app = Session(box, receiver=write)
            with ThreadPoolExecutor(1) as pool:
                future = pool.submit(app.run, model)
                try:
                    owner.post(1, "慢算 14 * 9")
                    self.assertTrue(started.wait(3))
                    owner.post(2, "先不用算啦，撤回吧。")
                    self.assertTrue(ready.wait(3))
                    owner.post(3, choice)
                finally:
                    box.close()
                    release.set()
                result = future.result(5)
            self.assertEqual(result["answers"],int(choice.startswith("保留")))
            self.assertEqual(app.usage()["total"],4)
