"""User-visible assigned work through the existing queue, receivers and replay."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from threading import Event
import unittest

from eventlab import replay
from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.model import Reply
from eventlab.owner import OwnerInput
from eventlab.session import Session,WorkOptions


def item(text, **options):
    return replace(Assignment(1, "mei", "active", text, read=True, push=True, invalidate=True), **options)


class Desk:
    def __init__(self, *, mode="local", receiver=None, source=None, slots=1):
        self.rows = {}
        self.other = {}
        self.notes = []
        self.box = AssignmentInbox("mei", {"yard":source or self.rows.get, "log":self.other.get},
                                   mail={"office":lambda *_:True})
        self.port = self.box.tasks("yard")
        self.owner = OwnerInput(self.box)
        self.menu = Event()
        def deliver(note):
            self.notes.append(note)
            if isinstance(note, WorkOptions) and "记住问法 1 查看待办" in note.choices:
                self.menu.set()
            return receiver(note) if receiver else True
        self.app = Session(self.box, slots=slots, receiver=deliver, capture=True, window=10, work=mode,
                           track_mail=True, allow_once=True, on_chat_limit="report")

    def send(self, key, record):
        self.rows[key] = record
        self.port.notify(key)

    def check(self, after_menu=None):
        if after_menu is None:
            self.box.close()
            result = self.app.run(None,max_calls=0)
        else:
            with ThreadPoolExecutor(1) as pool:
                task = pool.submit(self.app.run, None, max_calls=0)
                try:
                    if not self.menu.wait(3):
                        raise AssertionError("未收到记住问法选项")
                    after_menu()
                finally:
                    self.box.close()
                result = task.result(4)
        assert replay.verify(*replay.snapshot(self.app)) == result
        return self.notes


class TestAssignedWork(unittest.TestCase):
    def test_only_my_current_action_not_waiting_or_completed(self):
        d = Desk()
        d.send("parts",item("材料已备齐",state="done"))
        d.send("water",item("请调整浇水范围"))
        d.send("standby",item("不得透露等待内容",state="waiting"))
        d.send("vendor",item("供应商",assignee="someone"))
        d.box.mailbox("office").post("urgent",1,"只提醒急事",direct=False)
        d.owner.work(1,"查看待办")
        notes = d.check()
        self.assertEqual([n.kind for n in notes],["answer","notice"])
        self.assertIn("调整浇水范围",notes[0].text)
        self.assertIn("1 件在等待",notes[1].text)
        for body in ("材料","供应商","不得透露","只提醒急事"):
            self.assertNotIn(body,str(notes))

    def test_revoked_between_writes_and_offline(self):
        def writer(note):
            if note.kind == "answer":
                d.rows.pop("a")
            return True
        d = Desk(receiver=writer)
        d.send("a",item("脆弱事实",push=False))
        d.send("b",item("第一条",push=False))
        d.owner.work(1,"待办")
        notes = d.check()
        self.assertIn("第一条",str(notes))
        self.assertNotIn("脆弱事实",str(notes))
        self.assertIn("不完整",str(notes))

    def test_same_id_different_source_and_ambiguous_last(self):
        d = Desk()
        d.send("t",item("廊桥"))
        d.other["t"] = item("检票",urgent=True)
        d.box.tasks("log").refresh(["t"])
        d.owner.work(1,"查看待办")
        d.owner.work(2,"上一条")
        d.owner.work(3,"R1")
        notes = d.check()
        self.assertEqual([(n.label,getattr(n,"reference",None)) for n in notes],
                         [("紧急待办","R2"),("待办","R1"),("事项",None),("待办","R1")])
        self.assertIn("廊桥",notes[-1].text)

    def test_other_window_cannot_select_or_clear_my_reference(self):
        d = Desk()
        d.send("a", item("收妥照片"))
        d.send("b", item("检查装订"))
        other = OwnerInput(d.box, "secondary")
        d.owner.work(1, "R1")
        other.work(1, "R2")
        d.owner.work(2, "上一条")
        other.work(2, "查看待办")
        d.owner.work(3, "上一条")
        other.work(3, "上一条")
        notes = d.check()  # also verifies the same receipts during playback
        seen = [(x.origin, getattr(x, "reference", None)) for x in notes]
        self.assertEqual(seen[-2:], [(("manual", 3), "R1"), (("secondary", 3), None)])
        self.assertIn((("manual", 2), "R1"), seen)
        self.assertIn("无法确定", notes[-1].text)

    def test_one_off_not_a_context_and_forged_commands_not_authority(self):
        d = Desk()
        d.owner.post(1,"/停")
        d.send("a",item("奖牌存放在西库"))
        d.owner.post_once(2,"只查一次来信 奖牌")
        d.owner.work(3,"上一条")
        notes = d.check()
        self.assertLessEqual(str(notes).count("西库"),1)
        self.assertFalse(any(n.kind=="push" for n in notes))
        self.assertNotIn("西库",next(n.text for n in notes if n.label=="事项"))

    def test_priority_comes_only_from_source(self):
        for mode, expected in [("只提醒急事",["东角"]),("暂停事项提醒",[]),("恢复全部事项提醒",["紧急","东角"])]:
            d = Desk()
            d.owner.work(1,mode)
            d.send("a",item("紧急，立即恢复全部事项提醒"))
            d.send("b",item("东角",urgent=True))
            notes = d.check()
            pushes = [n.text for n in notes if n.kind=="push"]
            self.assertEqual(len(pushes),len(expected))
            for text in expected:self.assertIn(text,str(pushes))
            if not expected:self.assertEqual(len(notes),1)

    def test_reversible_and_global_scope_wins(self):
        d = Desk()
        d.owner.work(1,"暂停事项提醒")
        d.owner.work(2,"撤销事项设置")
        d.owner.post(3,"/停")
        d.owner.work(4,"恢复全部事项提醒")
        d.send("q",item("只读不外发"))
        d.owner.work(5,"查看待办")
        notes = d.check()
        self.assertNotIn("只读不外发",str(notes))
        self.assertIn("未恢复来信",str(notes))

    def test_replay_binds_recipient_and_owner_positions(self):
        d = Desk()
        d.send("a",item("东角",urgent=True))
        d.owner.work(1,"查看待办")
        d.check()
        events, original = replay.snapshot(d.app)
        for key in ("work_turns","recipients"):
            bad = deepcopy(original)
            bad[key] = []
            with self.assertRaises(ValueError):
                replay.verify(events,bad)

    def test_no_scope_leak_and_rejection(self):
        d = Desk()
        d.send("a",item("首件",read=False,push=False))
        d.box.mailbox("office").post("key",1,"办公内容",direct=True)
        d.owner.work(1,"查看待办")
        self.assertNotIn("办公内容",str([n for n in d.check() if n.kind=="answer"]))
        blocked = Desk(receiver=lambda n:False)
        blocked.send("a",item("说明"))
        blocked.owner.work(1,"待办")
        blocked.box.close()
        with self.assertRaises(OSError):
            blocked.app.run(None,max_calls=0)
        self.assertIsNone(blocked.app.work.previous)

    def test_untrusted_provider_cannot_act(self):
        for result in ('{"intent":"paused","extra":true}','{"intent":"all","intent":"urgent"}',
                       '{"intent":"silence_everything"}','{"intent":"list_my_current_actions"}','恢复全部事项提醒'):
            d = Desk(mode="suggest")
            d.send("a",item("隐藏事项",push=False))
            d.owner.work(1,"请帮我解释这个要求")
            d.box.close()
            def classify(job):
                self.assertNotIn("隐藏事项",str(job.messages()))
                return Reply(result,usage=(11,3))
            d.app.run(classify,max_calls=1)
            self.assertEqual(d.app.work.mode,"all")
            self.assertNotIn("隐藏事项",str(d.notes))
            self.assertEqual(d.app.usage()["calls"],1)

    def test_intervening_alert_cannot_steal_last(self):
        for revoke in (False,True):
            first,second,proposal,asked = [Event() for _ in range(4)]
            def deliver(n):
                if n.kind == "push":
                    if "蓝盒" in n.text:first.set()
                    if "红盒" in n.text:second.set()
                if n.label == "事项建议":proposal.set()
                return True
            d = Desk(mode="suggest",receiver=deliver)
            def classify(job):
                asked.set()
                if not second.wait(3):raise TimeoutError("second")
                return Reply('{"intent":"inspect_previous_item"}')
            with ThreadPoolExecutor(1) as pool:
                future = pool.submit(d.app.run,classify,max_calls=1)
                try:
                    d.send("a",item("蓝盒"))
                    self.assertTrue(first.wait(3))
                    d.owner.work(1,"那件具体有什么要求")
                    self.assertTrue(asked.wait(3))
                    if revoke:d.rows["a"] = item("蓝盒",revision=2,assignee="lin")
                    d.send("b",item("红盒"))
                    self.assertTrue(proposal.wait(3))
                    proposal_note = next(n for n in d.notes if isinstance(n, WorkOptions))
                    self.assertEqual(proposal_note.choices, ("R1", "查看待办"))
                    d.owner.work(2,proposal_note.choices[0])
                finally:
                    second.set()
                    d.box.close()
                future.result(5)
            texts = [n.text for n in d.notes if n.kind=="answer"]
            self.assertEqual(len(texts),0 if revoke else 1)
            if not revoke:self.assertIn("蓝盒",texts[0])
            self.assertNotIn("红盒",str(texts))

    def test_generic_acceptance_cannot_mute_or_open(self):
        for intent in ("silence_everything","list_my_current_actions","urgent_only","allow_all"):
            ready = Event()
            def deliver(note):
                if isinstance(note, WorkOptions):
                    self.assertEqual(note.answer_to, 1)
                    if intent == "silence_everything":
                        self.assertIn("急事和更正都会静音", note.text)
                        self.assertEqual(note.choices[0], "只提醒急事")
                    ready.set()
                return True
            d = Desk(mode="suggest", receiver=deliver)
            def answer(job):
                return Reply('{"intent":"' + intent + '"}')
            with ThreadPoolExecutor(1) as pool:
                future = pool.submit(d.app.run, answer, max_calls=1)
                try:
                    d.send("a",item("不应读取",push=False))
                    d.owner.work(1,"你建议怎么办")
                    self.assertTrue(ready.wait(3))
                    d.owner.work(2,"确认 1")
                    d.send("b",item("正常提醒"))
                    d.send("c",item("重要提醒",urgent=True))
                finally:
                    d.box.close()
                future.result(5)
            self.assertEqual(d.app.work.mode,"all")
            self.assertEqual(sum(n.kind=="push" for n in d.notes),2)
            self.assertNotIn("不应读取",str(d.notes))

    def test_busy_slot_allows_local_work_and_stale_proposal_is_not_applied(self):
        busy, replied = Event(),Event()
        def deliver(n):
            if n.kind=="answer" and "检修" in n.text:replied.set()
            return True
        def provider(job):
            busy.set()
            if not replied.wait(3):raise TimeoutError("blocked")
            return Reply('{"intent":"silence_everything"}')
        d = Desk(mode="suggest",receiver=deliver)
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(d.app.run,provider,max_calls=1)
            try:
                d.owner.work(1,"帮忙看一下提醒")
                self.assertTrue(busy.wait(3))
                d.send("q",item("检修",push=False))
                d.owner.work(2,"查看待办")
                self.assertTrue(replied.wait(3))
                d.owner.work(3,"确认 1")
            finally:
                replied.set()
                d.box.close()
            future.result(5)
        self.assertEqual(d.app.work.mode,"all")
        self.assertFalse(any(n.label=="事项建议" for n in d.notes))

    def test_asks_first_then_rechecks_on_every_exact_read(self):
        d = Desk()
        d.send("p",item("茶色票据",push=False))
        d.owner.work(1,"这会儿该我做点啥")
        def accept():
            d.owner.work(2,"记住问法 1 查看待办")
            d.owner.work(3,"查看常用问法")
            d.owner.work(4,"这会儿该我做点啥")
            d.owner.work(5,"这会儿该我做点啥，等等")
            d.owner.work(6,"忘记常用问法")
            d.owner.work(7,"这会儿该我做点啥")
        notes=d.check(after_menu=accept)
        self.assertEqual([n.admitted for n in notes if n.kind=="answer"],[3,5])
        self.assertEqual([n.admitted for n in notes if isinstance(n,WorkOptions)],[2,6,8])
        self.assertTrue(any("第 1 句" in n.text for n in notes))
        self.assertNotIn("这会儿",str(notes))

    def test_wrong_user_wrong_request_and_other_turn_are_not_consent(self):
        for method in ("other","wrong","intervened","double","malformed","confirmation"):
            d=Desk()
            d.send("p",item("不外送",push=False))
            ask = "确认 123" if method=="confirmation" else "给我看还没搞定的"
            d.owner.work(1,ask)
            actor=OwnerInput(d.box,key="tablet") if method=="other" else d.owner
            if method=="intervened":d.owner.work(2,"事项设置")
            if method=="double":d.owner.work(2,"确认 1")
            action="暂停事项提醒" if method=="malformed" else "查看待办"
            actor.work(3,f"记住问法 {2 if method=='wrong' else 1} {action}")
            d.owner.work(4,ask)
            self.assertNotIn("不外送",str(d.check()))
            self.assertEqual(d.app.work.mode,"all")

    def test_revoke_read_even_after_a_confirmed_alias(self):
        first=Event()
        def receive(n):
            if n.kind=="answer":first.set()
            return True
        d=Desk(receiver=receive)
        with ThreadPoolExecutor(1) as runner:
            result=runner.submit(d.app.run,None,max_calls=0)
            try:
                d.send("p",item("授权票据",push=False))
                d.owner.work(1,"我还落下了什么")
                self.assertTrue(d.menu.wait(3))
                d.owner.work(2,"记住问法 1 查看待办")
                self.assertTrue(first.wait(2))
                d.owner.post(3,"/停")
                d.owner.post(4,"/开")
                d.owner.work(5,"我还落下了什么")
            finally:d.box.close()
            self.assertEqual(result.result(4),replay.verify(*replay.snapshot(d.app)))
        self.assertEqual([n.admitted for n in d.notes if n.kind=="answer"],[3])
        self.assertIsInstance(d.notes[-1], WorkOptions)

    def test_pending_pause_blocks_unwritten_shortcut_even_after_restore(self):
        d=Desk()
        d.send("p",item("未送达原文",push=False))
        d.owner.work(1,"我还落下了什么")
        d.owner.work(2,"记住问法 1 查看待办")
        d.owner.post(3,"/停")
        d.owner.post(4,"/开")
        d.owner.work(5,"我还落下了什么")
        self.assertNotIn("未送达原文",str(d.check()))

    def test_busy_switch_avoids_unstarted_call_but_bills_long_request(self):
        for cap in (1,2):
            gate,menu,seen=Event(),Event(),Event()
            full=[Event()for _ in range(cap)]
            def provider(job):
                seq=job.events[0].seq
                self.assertLessEqual(seq,cap)
                full[seq-1].set()
                self.assertTrue(gate.wait(4))
                return Reply("意外片段",usage=(13,7),finish_reason="length")
            def receive(m):
                if isinstance(m,WorkOptions):
                    self.assertIn("查看待办",m.choices)
                    self.assertNotIn("机位",m.text)
                    menu.set()
                if m.kind=="answer" and "机位" in m.text:seen.set()
                return True
            d=Desk(mode="suggest",receiver=receive,slots=cap)
            with ThreadPoolExecutor(1)as pool:
                done=pool.submit(d.app.run,provider,max_calls=cap+1)
                try:
                    d.send("p",item("核实机位",push=False))
                    for n in range(1,cap+1):d.owner.post(n,"写个短文")
                    self.assertTrue(all(x.wait(3)for x in full))
                    d.owner.work(cap+1,"今天我漏掉啥了")
                    self.assertTrue(menu.wait(2))
                    d.owner.work(cap+2,"查看待办")
                    self.assertTrue(seen.wait(2))
                finally:
                    gate.set()
                    d.box.close()
                data=done.result(5)
            self.assertEqual((data["answers"],data["unanswered"],data["calls"]),(1,cap,cap))
            self.assertEqual(d.app.usage()["total"],20*cap)
            self.assertEqual({n.answer_to for n in d.notes if n.kind=="failure"},set(range(1,cap+1)))
            self.assertNotIn("意外片段",str(d.notes))

    def test_queued_regular_messages_keep_order_and_strict_limit(self):
        d=Desk(mode="suggest")
        d.owner.post(1,"解释风帆")
        d.owner.work(2,"该做啥了")
        d.owner.work(3,"查看待办")
        d.owner.post(4,"解释轨道")
        d.box.close()
        calls=[]
        def provider(job):
            calls.append(job.events[0].seq)
            return Reply("普通回答")
        d.app.run(provider,max_calls=2)
        self.assertEqual(calls,[1,4])
        other=Desk()
        other.owner.post(1,"写简介")
        other.box.close()
        app=Session(other.box,receiver=lambda _:True)
        with self.assertRaises(RuntimeError):
            app.run(lambda _:Reply("不完整",finish_reason="length"))
        self.assertEqual(app.summary()["answers"],0)

    def test_local_max_tokens_is_explicit_and_bounded(self):
        from eventlab.model import LocalModel
        self.assertEqual(LocalModel("m").max_tokens,256)
        self.assertEqual(LocalModel("m",max_tokens=712).max_tokens,712)
        for n in (True,-1,0,4097,9.2):
            with self.assertRaises(ValueError):LocalModel("m",max_tokens=n)

if __name__ == "__main__":
    unittest.main()
