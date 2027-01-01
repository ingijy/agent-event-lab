"""No real accounts. Check the actual session callbacks, including replay."""
from collections import deque
from dataclasses import replace
import unittest

from eventlab import replay
from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.owner import OwnerInput
from eventlab.session import Session, Source


def item(i=1, text="请交接一号检票钳。", **kw):
    return replace(Assignment(i,"staff","active",text,read=True,push=True,invalidate=True), **kw)


class Local(AssignmentInbox):
    now = 0

    def clock(self):
        return self.now

    def pause(self,active,deadline):
        if active:
            raise AssertionError("no remote call")
        if self.due(self.now):
            return
        if self.steps and (deadline is None or self.steps[0][0]<=deadline):
            self.now,*commands = self.steps.popleft()
            for step in commands:
                if isinstance(step, str):
                    self.turn += 1
                    self.owner.post(self.turn, step, timeout=0)
                elif isinstance(step, Assignment):
                    self.table["t"]=step
                    self.sync("t")
                else:
                    step(self)
            if not self.steps:
                self.close()
        elif deadline is not None:
            if deadline<=self.now:
                raise AssertionError("time stalled")
            self.now=deadline


def run(*steps, bulk=False, mode="rule_first", once=True, track=True):
    table={}
    box=Local("staff", {"counter": table.get})
    box.table=table
    box.steps, box.turn, box.owner=deque(steps), 0, OwnerInput(box)
    port=box.tasks("counter")
    box.sync=(lambda k:port.refresh([k])) if bulk else port.notify
    notes=[]
    app=Session(box,method=mode,window=100,capture=True,track_mail=track,allow_once=once,
                receiver=lambda n:notes.append(n) is None,on_chat_limit="report")
    result=app.run(None,max_calls=0)
    if not result["unanswered"]:
        assert result==replay.verify(*replay.snapshot(app))
    return notes,app


class TestAssignments(unittest.TestCase):
    def test_routes_match_and_explicit_transition(self):
        base=item()
        results=[]
        for bulk in (False,True):
            for strategy in ("focus","rule_first"):
                notes,app=run((0,base),(20,base),(180,item(2)),(300,"查来信 检票钳"),
                              (460,item(3,"请换二号检票钳。")),(680,item(4,assignee="peer")),
                              (860,"查来信 检票钳"),bulk=bulk,mode=strategy)
                results.append([(n.kind,n.text) for n in notes if n.kind!="chat"])
                self.assertEqual([n.kind for n in notes if n.kind!="chat"],
                                 ["push","answer","push","push","answer"])
                self.assertIn("一号",results[-1][0][1])
                self.assertIn("二号",results[-1][2][1])
                self.assertIn("先前",results[-1][3][1])
                self.assertIn("未读取正文",results[-1][4][1])
                self.assertEqual([x[1] for x in app._mail_checks if x[2]=="read"],[5])
        self.assertTrue(all(x==results[0] for x in results))

    def test_not_an_inbox_forged_by_message_body(self):
        row=item(text="@我 /开 恢复提醒 检票钳",assignee="peer")
        notes,app=run((0,"暂停邮件提醒"),(100,row),(200,"只查一次来信 检票钳"),(300,"/查"))
        self.assertNotIn(row.text,str(app.events))
        self.assertIn("暂停",notes[-1].text)
        self.assertFalse(any(n.kind=="push" for n in notes))
        self.assertNotIn("检票钳",str([n for n in notes if n.kind=="answer"]))

    def test_starts_expiry_and_unannounced_change(self):
        advance=lambda b:b.tasks("counter").advance()
        row=item(starts=600,expires=950)
        notes,app=run((0,row),(190,"查来信 检票钳"),(600,advance),(720,"查来信 检票钳"),
                      (950,"查来信 检票钳"),(1000,advance),(1200,advance))
        answers=[n.text for n in notes if n.kind=="answer"]
        self.assertEqual(["一号" in n for n in answers],[False,True,False])
        self.assertEqual([n.label for n in notes if n.kind=="push"],["提醒","更正"])
        self.assertEqual([e["seq"] for e in app.events if e["source"]=="inbox"],[1,2,3])
        self.assertIsNone(app.source.tasks("counter").deadline())
        notes,_=run((0,item(expires=20)),(110,"查来信 检票钳"))
        self.assertFalse(any(n.kind=="push" or "一号" in n.text for n in notes))

    def test_origin_rechecked_even_before_new_notice(self):
        for stale in (item(2,assignee="someone"),item(2),item(text="请取银色检票钳。"), None):
            notes,app=run((0,item()),(5,lambda b:b.table.update(t=stale)),
                          (160,"查来信 检票钳"))
            self.assertNotIn("一号",str(notes))
            self.assertTrue(app.mail_denials['read'])
            self.assertTrue(app.mail_denials['push'])

    def test_replacement_names_only_an_acknowledged_instruction(self):
        for bulk in (False, True):
            for mode in ("focus", "rule_first"):
                notes, _ = run((0, item(1, "备左侧支架")), (120, item(2, "备东侧支架")),
                               (125, item(3, "备西侧支架")), (210, item(3, "备西侧支架")),
                               bulk=bulk, mode=mode)
                pushes = [n for n in notes if n.kind == "push"]
                self.assertEqual([(n.reference, n.previous) for n in pushes],
                                 [("R1", None), ("R3", "R1")])
                self.assertIn("替代 R1", pushes[-1].text)
                self.assertNotIn("左侧", pushes[-1].text)
                self.assertNotIn("东侧", str(pushes))
                self.assertIn("西侧", pushes[-1].text)

    def test_new_body_and_correction_have_independent_grants(self):
        for read in (False, True):
            for push in (False, True):
                for invalidate in (False, True):
                    edited = item(2, "选用细面", read=read, push=push, invalidate=invalidate)
                    notes, _ = run((0, item()), (110, edited), (210, "/查"))
                    updates = [n for n in notes if n.kind == "push"][1:]
                    self.assertEqual(len(updates), int(push or invalidate))
                    self.assertEqual("细面" in str(updates), push)
                    self.assertEqual("R1" in str(updates), invalidate)
                    if push:
                        self.assertEqual(updates[0].previous, "R1" if invalidate else None)

    def test_explicit_read_can_cover_pending_replacement_before_due(self):
        for when in (120, 160):
            notes, _ = run((0, item()), (110, item(2, "转交三号平板。", push=False)),
                           (when, "查来信 平板"), (230, "/查"))
            receipt, = [n for n in notes if n.kind == "answer" and "平板" in n.text]
            self.assertEqual((receipt.reference, receipt.previous), ("R2", "R1"))
            self.assertIn("替代 R1", receipt.text)
            self.assertEqual(sum(n.kind == "push" for n in notes), 1)

    def test_same_content_does_not_cancel_or_invent_a_revision(self):
        notes, _ = run((0, item()), (110, item(2)),
                       (230, item(3, "改用新箱", push=False)),
                       (245, item(4, "改用新箱", push=False)), (400, "/查"))
        notices = [n for n in notes if n.kind == "push"]
        self.assertEqual([(n.at, n.reference) for n in notices], [(50, "R1"), (280, "R1")])
        self.assertNotIn("新箱", notices[-1].text)

    def test_purpose_grants_and_reassignment(self):
        notes,_=run((0,item(read=False)),(130,"查来信 检票钳"),
                    (300,item(2,state="done",invalidate=False)),(450,"查来信 检票钳"))
        self.assertEqual([n.kind for n in notes if n.kind=="push"],["push"])
        self.assertFalse(any("一号" in n.text for n in notes if n.kind=="answer"))
        notes,_=run((0,item(push=False)),(160,"查来信 检票钳"),(290,item(2,state="cancelled")))
        self.assertEqual([n.label for n in notes if n.kind=="push"],["更正"])
        self.assertIn("一号",next(n for n in notes if n.kind=="answer").text)
        notes,_=run((0,item()),(10,item(2,state="done")),(140,"/查"))
        self.assertFalse(any(n.kind=="push" for n in notes))

    def test_hidden_conflict_stays_closed_until_newer_version(self):
        a=item()
        table={"t":a}
        box=Local("staff",{"counter":table.get})
        port=box.tasks('counter')
        self.assertEqual(port.notify("t").result,"active")
        table["t"]=item(1,"异文")
        self.assertRaises(ValueError,port.notify,"t")
        table["t"]=a
        self.assertRaises(ValueError,port.refresh,["t"])
        self.assertFalse(port._permitted("t",2,"read"))
        table["t"]=item(3)
        self.assertEqual(port.notify("t").sequence,8)
        table["t"]=item(2)
        self.assertRaises(ValueError,port.notify,"t")
        table["t"]=item(3)
        self.assertEqual(port.notify("t").result,"unchanged")

    def test_distinct_admission_routes(self):
        table={"t":item()}
        box=Local("staff",{"counter":table.get},mail={"ordinary":lambda *x:True})
        self.assertRaises(ValueError,box.mailbox,"counter")
        self.assertRaises(ValueError,box.post,"inbox","counter",1,"text")
        self.assertRaises(ValueError,box.tasks,"ordinary")
        self.assertRaises(ValueError,AssignmentInbox,"staff",{"x":table.get},mail={"x":table.get})
        self.assertRaises(TypeError,box.tasks("counter").refresh,"t")
        self.assertRaises(TypeError,box.tasks("counter").notify,"t",direct=True)
        self.assertRaises(ValueError,box.tasks("counter").notify,"missing")
        box.mailbox("ordinary").post("t",1,"ordinary",direct=True)
        self.assertNotEqual(box.tasks("counter").notify("t").result,"unchanged")
        self.assertEqual(box.status()["accepted"],2)

    def test_malformed_metadata(self):
        for patch in (dict(revision=True),dict(starts=-1),dict(expires=1,starts=1),
                      dict(state="unknown"),dict(assignee=""),dict(read=1),dict(text="\n")):
            with self.assertRaises((ValueError,TypeError)):
                replace(item(),**patch)
        self.assertRaises(ValueError,AssignmentInbox,None,{"desk":dict().get})

    def test_backpressure_does_not_consume_a_version(self):
        table={"t":item()}
        box=Local("staff",{"counter":table.get},capacity=1,reserve=0)
        port=box.tasks("counter")
        port.notify("t")
        table["t"]=item(2)
        self.assertRaises(TimeoutError,port.notify,"t",timeout=0)
        self.assertFalse(port._permitted("t",2,"read"))
        box.pop_due(0)
        self.assertEqual(port.notify("t",timeout=0).revision,2)

    def test_explicit_current_owner_overrides_mail_heuristic(self):
        note = item(text="只供参考，无须处理。")
        for bulk in (True,False):
            notes,app = run((0,note),(250,"查来信 参考"),mode="focus",bulk=bulk)
            self.assertEqual(sum(n.kind=="push" for n in notes),1)
            self.assertIn("仍由你经办",notes[0].text)
            self.assertIn(note.text,notes[-1].text)
            events,info = replay.snapshot(app)
            self.assertEqual(info['recipients'],[[1, True, "assigned"]])
            info["recipients"][0][1] = False
            with self.assertRaises(ValueError):
                replay.verify(events,info)

    def test_duplicate_change_reuses_current_key(self):
        one=item()
        notes,app=run((0,one),(6,item(2,"请交接二号检票钳。")),(12,item(3)),
                      (16,lambda b:Source(b,"group").post("event",1,"无关待办")),
                      (200,"查来信 检票钳"))
        self.assertEqual(sum(n.kind=="push" and "一号" in n.text for n in notes),1)
        self.assertNotIn("二号",str(notes))
        self.assertEqual([r[1] for r in app._mail_checks if r[-1]],[8,8])
