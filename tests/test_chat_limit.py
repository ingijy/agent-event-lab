"""Call limits and local receipts are independent. All providers in this file are stubs."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event
import unittest

from eventlab.devices import MeterSession, MeterSpec
from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.replay import snapshot, verify
from eventlab.session import Mailboxes, OwnerInput, Session


class RefusalTests(unittest.TestCase):
    def test_strict_default_and_limits(self):
        for option in (True, 0, None, "unknown"):
            with self.assertRaises(ValueError):
                Session(LiveInbox(), on_chat_limit=option)
        box = LiveInbox()
        OwnerInput(box).post(1, "请给画室起一个名字")
        box.close()
        with self.assertRaisesRegex(RuntimeError, "budget exceeded"):
            Session(box, receiver=lambda m: True).run(None, max_calls=0)

    def test_no_budget_and_later_correction_on_the_same_device_replay(self):
        written = []
        box = Mailboxes({"desk":lambda *a: True},explicit_recipients=True)
        app = MeterSession(box, {"a":MeterSpec("装订机","钉数","枚",300,5,5000)},
                           receiver=lambda m:written.append(m) is None, track_mail=True,
                           on_chat_limit="report", capture=True, allow_once=True, window=8)
        app.open("a").post(1,box.clock(),220)
        user = OwnerInput(box)
        user.post(1, "/停")
        box.mailbox("desk").post("labels",1,"标签留给印刷部。",direct=True)
        user.post(2,"请帮我拟个口号")
        user.post_once(3,"只查一次来信 标签")
        user.post(4,"查来信 标签")
        def receive(note):
            written.append(note)
            if note.kind == "failure":
                user.post(5,"/开")
                box.mailbox("desk").post("labels",2,"标签改给楼下收发室。",direct=True)
                box.close()
            return True
        app.receiver = receive
        summary = app.run(None,max_calls=0)
        self.assertEqual((summary["unanswered"],summary["answers"],summary["calls"]),(1,2,0))
        self.assertEqual([n.kind for n in written if n.kind in ("push","answer","failure")],
                         ["answer","answer","failure","push"])
        self.assertEqual(written[-1].reference,"R2")
        self.assertIn("楼下",written[-1].text)
        events,meta = snapshot(app)
        self.assertEqual(summary,verify(events,meta))
        other = deepcopy(meta)
        other["summary"]["unanswered"]=0
        with self.assertRaises(ValueError):
            verify(events,other)

    def test_full_pool_cannot_delay_failure_or_changed_assignment(self):
        for slots in (1,2):
            for method in ("focus","rule_first"):
                with self.subTest(slots=slots,method=method):
                    self.check_pool(slots,method)

    def check_pool(self,slots,method):
        gate,started,limited,done = Event(),Event(),Event(),Event()
        notes,calls = [],[]
        def provider(job):
            calls.append(job.events[0].value)
            if len(calls)==slots:
                started.set()
            if not gate.wait(5):
                raise TimeoutError()
            return Reply("模拟答复")
        def receive(note):
            notes.append(note)
            if note.kind=="failure":
                limited.set()
            if note.kind=="push" and "东库" in note.text:
                done.set()
            return True
        box = LiveInbox()
        owner = OwnerInput(box)
        app = Session(box,method,slots=slots,window=8,receiver=receive,on_chat_limit="report")
        with ThreadPoolExecutor(max_workers=1) as p:
            result=p.submit(app.run, provider, max_calls=slots)
            try:
                for n in range(slots):
                    owner.post(n+1,f"请写一个标题{n}")
                self.assertTrue(started.wait(3))
                owner.post(slots+1,"能帮我编排故事吗")
                self.assertTrue(limited.wait(3))
                box.post("inbox","shift",1,"@我 请送东库。")
                self.assertTrue(done.wait(3))
                self.assertEqual(len(calls),slots)
            finally:
                gate.set()
                box.close()
            summary=result.result(timeout=5)
            self.assertEqual(summary["unanswered"],1)
            self.assertEqual((summary["alerts"],summary["calls"],summary["answers"]),(1,slots,slots))

    def test_lookup_control_is_not_free_chat(self):
        box=LiveInbox()
        user=OwnerInput(box)
        for text in ("帮忙核对信件","只查一次来信 怎么用","/开","普通对话"):
            with self.assertRaises(ValueError):
                user.post_once(1,text)
        self.assertEqual(box.status()["accepted"],0)
        user.post_once(1,"只查一次来信 试卷")
        box.close()
        notices=[]
        summary=Session(box,receiver=lambda m:notices.append(m) is None,on_chat_limit="report").run(None,max_calls=0)
        self.assertEqual((summary["unanswered"],summary["calls"]),(0,0))
        self.assertIn("未读取正文",notices[-1].text)

    def test_receiver_refusal_remains_an_error(self):
        box=LiveInbox()
        OwnerInput(box).post(1,"请编排故事")
        box.close()
        with self.assertRaises(OSError):
            Session(box,on_chat_limit="report",receiver=lambda m:m.kind!="failure").run(None,max_calls=0)
