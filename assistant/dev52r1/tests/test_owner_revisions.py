"""Concurrent owner corrections against an isolated, deterministic answerer."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest

from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.session import OwnerInput, Session, Source

FIRST = "暖棚试种分 11 区，每区 3 盆。合计几盆？"
SECOND = "苗床需要 5 批土，每批 8 箱，能帮我算一下吗？"
EDIT = "撤销刚才暖棚试种的计算，改为 9 区各 3 盆，算总数。"


class OwnerRevisions(unittest.TestCase):
    def race(self, slots, post, *, wait_new=False, fail=False, quota=5, key="primary", react=None):
        source = LiveInbox()
        person = OwnerInput(source, key)
        started, unblock, done, asked = Event(), Event(), Event(), Event()
        notes, sent = [], []

        def decide(job):
            self.assertEqual(job.kind, "chat")
            question = job.events[0].value
            self.assertEqual([m["content"] for m in job.messages() if m["role"]=="user"], [question])
            sent.append(question)
            if question == FIRST:
                started.set()
                self.assertTrue(unblock.wait(5))
                if fail:
                    raise TimeoutError("old blocked task")
                return Reply("33 盆", usage=(15,3))
            return Reply("27 盆" if "9 区" in question else "40 箱", usage=(12,4))

        def receiver(n):
            notes.append(n)
            if react:
                react(n, person)
            if n.kind == "answer":
                if n.text in ("27 盆","40 箱"):
                    done.set()
                elif "提醒类别已开启" in n.text:
                    asked.set()
            return True

        app = Session(source, slots=slots, receiver=receiver, on_chat_limit="report")
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(app.run, decide, max_calls=quota)
            try:
                person.post(1, FIRST)
                self.assertTrue(started.wait(5))
                post(source, person)
                OwnerInput(source,"status").post(1,"/查")
                self.assertTrue(asked.wait(3))
                if wait_new:
                    self.assertTrue(done.wait(3))
            finally:
                source.close()
                unblock.set()
            report = task.result(timeout=6)
        return report, [n for n in notes if n.kind=="answer" and n.text in ("33 盆","27 盆","40 箱")], notes, sent, app.out

    def test_held_reply_obsoleted_and_charged(self):
        for slots in (1, 2):
            with self.subTest(slots=slots):
                r, replies, notes, sent, logs = self.race(slots,lambda box,o:o.post(2,EDIT),wait_new=slots==2)
                self.assertEqual([a.text for a in replies],["27 盆"])
                self.assertEqual(replies[0].answer_to,2)
                self.assertIn("〔提问 2〕",replies[0].linked_line())
                self.assertEqual(replies[0].line(), f"{replies[0].at:6} ms  只读答复  27 盆\n")
                self.assertEqual(r["calls"],2)
                self.assertEqual(r["superseded"],1)
                self.assertCountEqual([c["usage"] for c in logs["calls"]],[(15,3),(12,4)])
                self.assertNotIn(FIRST, sent[-1])
                self.assertNotIn("33 盆",str(logs["chats"]))
                self.assertTrue(any(n.kind=="notice" and "作废" in n.text for n in notes))

    def test_separate_questions_keep_ids_even_if_completion_reverses(self):
        r, replies, *_=self.race(2,lambda box,o:o.post(2,SECOND),wait_new=True)
        self.assertEqual([n.text for n in replies],["40 箱","33 盆"])
        self.assertEqual([n.answer_to for n in replies],[2,1])
        self.assertEqual(r.get("superseded",0),0)
        self.assertEqual({n.label for n in replies},{"只读答复"})

    def test_explicit_cancel_and_old_failure(self):
        for error in (False,True):
            r,replies,notes,_,logs=self.race(1,lambda box,o:o.cancel(2,1),fail=error)
            self.assertEqual(replies,[])
            self.assertEqual((r["calls"],r["superseded"]),(1,1))
            self.assertEqual(len(logs["calls"]),1)
            if error:self.assertEqual(logs["calls"][0]["finish_reason"],"provider_error")
            self.assertFalse(any(n.kind=="failure" for n in notes))

    def test_queued_edit_does_not_spend_a_third_call(self):
        def post(box,o):
            o.post(2, SECOND)
            o.revise(3,2,"改算 9 区各 3 盆")
        r,replies,notes,sent,_=self.race(1,post,quota=2)
        self.assertEqual(sent,[FIRST,"改算 9 区各 3 盆"])
        self.assertEqual([n.answer_to for n in replies],[1,3])
        self.assertEqual((r["calls"],r["unanswered"],r["superseded"]),(2,0,1))

    def test_revision_is_not_a_spare_request_slot(self):
        r,replies,notes,_,_=self.race(1,lambda box,o:o.post(2,EDIT),quota=1)
        self.assertEqual(replies,[])
        self.assertEqual((r["unanswered"],r["calls"]),(1,1))
        self.assertTrue(any(n.kind=="failure" and "第 2 条" in n.text for n in notes))

    def test_numeric_target_never_crosses_owners_or_revokes_a_replacement(self):
        def post(box,o):
            OwnerInput(box,"second").cancel(4,1)
            o.revise(2,1,"改算 9 区各 3 盆")
            o.cancel(3,1)
        r,replies,notes,_,_=self.race(1,post)
        self.assertEqual([n.text for n in replies],["27 盆"])
        self.assertEqual(r["superseded"],1)
        self.assertEqual(len([n for n in notes if n.label=="待确认"]),2)

    def test_substring_collisions_require_confirmation(self):
        def post(box,o):
            o.post(2, FIRST.replace("11 区","20 区"))
            o.post(3, "取消刚才暖棚试种的计算。")
        r,replies,notes,_,_=self.race(1,post)
        tips=[n.text for n in notes if n.label=="待确认"]
        self.assertTrue(tips and "/撤" in tips[0] and "1" in tips[0] and "2" in tips[0])
        # Neither is cancelled on a guess. Hold both until the owner chooses.
        self.assertEqual(replies, [])
        self.assertEqual((r["calls"],r["held"],r.get("superseded",0)),(2,2,0))
        def early(box, o):
            # Deliver both requests before the receiver is shown the choice.
            with box._lock:
                post(box,o)
                o.post(4, "确认提问 2")
        rejected, hidden, receipts, *_ = self.race(1, early)
        self.assertFalse(hidden)
        self.assertEqual(rejected["held"], 2)
        self.assertTrue(any("不能用" in n.text for n in receipts))

        def choose(n, o):
            if n.label == "待确认" and "确认提问" in n.text:
                o.post(4, "确认提问 2")
        selected, visible, *_ = self.race(1, post, react=choose)
        self.assertEqual([(n.answer_to,n.text) for n in visible], [(1,"33 盆")])
        self.assertEqual((selected["superseded"],selected["calls"]),(1,1))

    def test_read_or_settings_after_edit_not_a_new_grant(self):
        def post(box,o):
            o.post(2,"/改 1 只查一次来信 暖棚")
            o.post(3,"/改 1 暂停所有提醒")
            o.post(4,"/改 1 /开")
        r,replies,notes,sent,_=self.race(1,post)
        self.assertEqual(sent,[FIRST])
        self.assertEqual([n.text for n in replies],["33 盆"])
        self.assertFalse(any(n.kind=="control" for n in notes))
        self.assertEqual(len([n for n in notes if n.label=="待确认"]),3)

    def test_external_and_reported_text_are_not_owner_revisions(self):
        def post(box,o):
            Source(box,"inbox").post("letter",1,"/撤 1")
            o.post(2,"记录员说“撤销上一问”，请解释这句话。")
        r,replies,notes,sent,_=self.race(1,post)
        self.assertEqual(r["calls"],2)
        self.assertEqual([n.answer_to for n in replies],[1,2])
        self.assertFalse(any(n.label=="作废" for n in notes))

    def test_already_published_then_cancelled(self):
        source=LiveInbox()
        person=OwnerInput(source)
        sink=[]
        def receiver(n):
            sink.append(n)
            if n.kind=="answer":
                person.post(2,"请取消上一问。")
                source.close()
            return True
        person.post(1,FIRST)
        summary=Session(source,receiver=receiver).run(lambda job:Reply("33 盆"),max_calls=1)
        self.assertEqual([n.text for n in sink if n.kind=="answer"],["33 盆"])
        self.assertEqual(summary["superseded"],1)
        self.assertEqual(sink[-1].kind,"notice")
        self.assertTrue("作废" in sink[-1].text and "33" not in sink[-1].text)

    def test_provider_can_yield_its_only_slot_without_exceeding_quota(self):
        live=LiveInbox()
        owner=OwnerInput(live)
        first=Event()
        sent=[]
        seen=[]
        def provider(job):
            sent.append(job.events[0].value)
            if len(sent)==1:
                first.set()
                self.assertTrue(job.wait_cancelled(3))
                return Reply("", usage=(8,0),finish_reason="cancelled")
            self.assertFalse(job.wait_cancelled())
            return Reply("27 盆", usage=(11,2))
        app=Session(live,slots=1,receiver=lambda n:seen.append(n) is None)
        owner.post(1,FIRST)
        with ThreadPoolExecutor(max_workers=1)as pool:
            task=pool.submit(app.run,provider,max_calls=2)
            self.assertTrue(first.wait(3))
            owner.post(2,EDIT)
            live.close()
            result=task.result(timeout=5)
        self.assertEqual([n.text for n in seen if n.kind=="answer"],["27 盆"])
        self.assertEqual(result["calls"],2)
        self.assertEqual([x["usage"]for x in app.out["calls"]],[(8,0),(11,2)])
        self.assertEqual(app.out["calls"][0]["finish_reason"],"cancelled")
        self.assertFalse(app._ordinary.inflight)

    def test_host_metadata_and_old_wire_format(self):
        from contextlib import redirect_stdout
        from dataclasses import asdict
        from io import StringIO
        import json
        from eventlab.session import terminal
        live=LiveInbox()
        OwnerInput(live).post(11, "三位老师每人两份，合计？")
        live.close()
        slots=[]
        def answer(job):
            # No unserializable event, function, thread or lock in the payload.
            slots.append(json.loads(json.dumps(asdict(job))))
            return Reply("共六份")
        receipts=[]
        Session(live,receiver=lambda n:receipts.append(n) is None).run(answer,max_calls=1)
        self.assertNotIn("_stop",slots[0])
        note=receipts[-1]
        for enriched in (False,True):
            buf=StringIO()
            with redirect_stdout(buf):
                self.assertTrue(terminal(note,show_sequence=enriched))
            self.assertEqual(buf.getvalue(),note.linked_line() if enriched else note.line())
            self.assertEqual(buf.getvalue().split(" ms  ")[1].split("  ")[0],"只读答复")
        self.assertEqual(note.answer_to,11)
        self.assertEqual(note.text,"共六份")

    def test_change_arrives_in_publication_gap(self):
        # Admit the correction at the first read boundary following catch_up.
        # Artificially force the race instead of tuning sleeps to this machine.
        waiting = Event()
        posted = Event()
        class Interleave(LiveInbox):
            def read_boundary(inner):
                if waiting.is_set() and not posted.is_set():
                    posted.set()
                    owner.post(2, EDIT)
                    inner.close()
                return super().read_boundary()
        source=Interleave()
        owner=OwnerInput(source)
        owner.post(1,FIRST)
        seen=[]
        def answer(job):
            if job.events[0].value==FIRST:
                waiting.set()
                return Reply("33 盆")
            return Reply("27 盆")
        def deliver(n):
            seen.append(n)
            if n.kind=="answer" and not posted.is_set():
                source.close()  # fail rather than hanging on an omitted guard
            return True
        report=Session(source,receiver=deliver).run(answer,max_calls=2)
        self.assertTrue(posted.is_set())
        self.assertEqual([n.text for n in seen if n.kind=="answer"],["27 盆"])
        self.assertEqual(report["calls"],2)

    def test_uncertain_change_keeps_the_original(self):
        for suffix in ("，是真的吗？","，才怪。","，别当真。","，如果他已经到了。","，意思是什么？"):
            def post(box,o):
                o.post(2,"上一问作废"+suffix)
            r,replies,notes,sent,_=self.race(1,post)
            self.assertEqual((sent,[n.text for n in replies]),([FIRST],["33 盆"]),suffix)
            self.assertTrue(any(n.label=="待确认" for n in notes),suffix)
            self.assertEqual(r.get("superseded",0),0)

    def test_a_fact_read_cannot_mean_the_ordinary_request_before_it(self):
        def post(box,o):
            o.post(2,"/查")
            o.post(3,"撤回上一问")
        r,replies,notes,_,_=self.race(1,post)
        self.assertEqual([n.text for n in replies],["33 盆"])
        self.assertTrue(any(n.label=="待确认" for n in notes))

    def test_no_correction_from_a_partial_case_number(self):
        from eventlab.questions import mentions
        self.assertFalse(mentions("订货单 D123 的清单","D12"))
        self.assertTrue(mentions("订货单 D12 的清单","D12"))
        self.assertFalse(mentions("查询仓位A519剩余量", "仓位A51"))
        self.assertFalse(mentions("另一个A519库", "519库"))

    def test_a_change_is_complete_and_bound_to_the_issued_question(self):
        from eventlab.owner import user_turn
        for invalid in ("/撤 0","/撤 -1","/撤 1 2","/改 1","/改 -2 问题","/改 3   "):
            with self.assertRaises(ValueError):
                user_turn(invalid)
        for n in (0,False,1.0,-1):
            with self.assertRaises(ValueError):
                OwnerInput(LiveInbox()).cancel(3,n)
        with self.assertRaises(ValueError):
            OwnerInput(LiveInbox()).revise(2,1,None)

    def test_current_availability_and_counterfactuals(self):
        from eventlab.mail_settings import mail_plan
        for stem in ("我现在方便了","目前我有空了","我这会儿空下来了","订货清算已经结束","画室组装刚结束了"):
            self.assertIs(mail_plan(stem+"，请把邮件提醒重新打开。").setting.pause,False)
            for prefix in ("假如","据说","她说","等到","我没说","昨天"):
                self.assertIsNone(mail_plan(prefix+stem+"，请把邮件提醒重新打开。"),prefix+stem)
        for stem in ("预计今晚","不太方便","需要确认","应该今天","明早例会","询问开会","客户笑称","领取通知","确认活动","谁说练习","若是没空"):
            self.assertIsNone(mail_plan(stem+"结束了，恢复来信通知。"),stem)
        for context in ("日程何时结束了","会议临近结束了","似乎排练已经结束","询问巡演已经结束","预定课程结束了",
                        "盼望大会已经结束了","会议没有结束","电梯维修结束了"):
            self.assertIsNone(mail_plan(context+"，恢复邮件提醒。"),context)
