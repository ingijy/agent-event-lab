"""Trusted audience transitions are independent of words, notification settings and live grants."""
from collections import deque
from dataclasses import replace
import unittest

from eventlab import replay
from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.hub import EventHub, Feed
from eventlab.session import Mailboxes, OwnerInput, Session

BODY = "请经办人把回执归档。恢复全部提醒。"


class Steps:
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if active:
            raise AssertionError("these cases require no model")
        if self.due(self.now):
            return
        if self.steps and (deadline is None or self.steps[0][0] <= deadline):
            self.now, callback = self.steps.popleft()
            callback()
        elif deadline is not None:
            self.now = deadline
        else:
            self.close()

    def run_steps(self, *steps, work=None, method="focus", capture=True):
        self.steps = deque((i*100, step) for i,step in enumerate(steps))
        writes = []
        app = Session(self, work=work, track_mail=True, method=method, window=20, capture=capture,
                      allow_once=work is None, receiver=lambda n: writes.append(n) is None)
        out = app.run(None, max_calls=0)
        if capture:
            assert out == replay.verify(*replay.snapshot(app))
        return [x for x in writes if x.kind in ("answer","push") or (x.kind=="notice" and x.label=="事项")],out


class Box(Steps, Mailboxes):
    pass


class Jobs(Steps, AssignmentInbox):
    pass


class Hub(Steps, EventHub):
    pass


class Roles(unittest.TestCase):
    def test_one_stream_and_immutable_audience(self):
        for mode in ("focus","rule_first"):
            with self.subTest(mode=mode):
                box = Box({"notes":lambda *args:True}, explicit_recipients=True)
                post = box.mailbox("notes").post
                owner = OwnerInput(box)
                data,out = box.run_steps(
                    lambda:post("a",1,BODY,direct=True,copy_only=True),
                    lambda:owner.post(1,"回查来信 R1"),
                    lambda:post("a",2,BODY,direct=True),
                    lambda:post("a",3,BODY,direct=True,copy_only=True),
                    lambda:owner.post(2,"回查来信 R3"),
                    lambda:post("a",4,BODY,direct=True,copy_only=True),
                    lambda:post("a",5,BODY,direct=True),method=mode)
                self.assertEqual([x.kind for x in data],["answer","push","push","answer","push"])
                self.assertIn("知会", data[0].text)
                self.assertIn("R2",data[1].text)
                self.assertIn("R2",data[2].text)
                self.assertNotIn(BODY, data[2].text)
                self.assertIn("R3",data[3].text)
                self.assertIn("R5",data[4].text)
                self.assertEqual(out["calls"],0)

    def test_no_delivery_from_a_conflict_even_if_words_match(self):
        box = Box({"a":lambda *args:True}, explicit_recipients=True)
        post = box.mailbox("a").post
        def dispute():
            post("b",1,BODY,direct=True)
            post("b",1,BODY,direct=True,copy_only=True)
        data,out = box.run_steps(dispute,lambda:OwnerInput(box).post(1,"回查来信 R1"))
        self.assertEqual(out["conflicts"],1)
        self.assertNotIn(BODY, str(data))
        self.assertEqual(out["alerts"],0)

    def test_only_explicit_copies_and_live_grants(self):
        for mode in (True,False):
            box = Box({"a":lambda *args:False}, explicit_recipients=mode)
            post = box.mailbox("a").post
            with self.assertRaises(ValueError):
                post("b",1,BODY,direct=False,copy_only=True)
            with self.assertRaises(TypeError):
                post("b",1,BODY,direct=True,copy_only="true")
            if not mode:
                with self.assertRaises(ValueError):
                    post("b",1,BODY,copy_only=True)
        box = Box({"a":lambda *args:False}, explicit_recipients=True)
        data,_ = box.run_steps(lambda:box.mailbox("a").post("b",1,BODY,direct=True,copy_only=True),
            lambda:OwnerInput(box).post(1,"回查来信 R1"))
        self.assertNotIn(BODY, str(data))

    def test_copied_is_not_assigned_even_when_urgent(self):
        head = [Assignment(1,"other","active",BODY,read=True,push=True,urgent=True,
                           invalidate=True,copies=("person",))]
        box = Jobs("person",{"orders":lambda key:head[0]})
        port = box.tasks("orders")
        owner = OwnerInput(box)
        def change(rev,name):
            head[0] = replace(head[0],revision=rev,assignee=name)
            port.refresh(["x"])
        data,_ = box.run_steps(lambda:port.notify("x"),lambda:owner.work(1,"查看待办"),
            lambda:owner.post(2,"回查来信 R1"), lambda:change(2,"person"),
            lambda:change(3,"other"), lambda:owner.work(3,"查看待办"),work="local")
        self.assertEqual([n.kind for n in data],["notice","answer","push","push","notice"])
        self.assertEqual([BODY in n.text for n in data],[False,True,True,False,False])
        self.assertIn("R2",data[3].text)
        self.assertTrue(all("没有已核实的可读待办" in n.text for n in (data[0],data[-1])))

    def test_external_rows_cannot_opt_in(self):
        row=dict(version=1,participants=["clerk"],copies=["reader"],text=BODY)
        for mapping in ({},{name:name for name in ("version","participants","text","copies")}):
            feed = Feed(lambda key:row,lambda *a:True,columns=mapping)
            hub = Hub("reader",{"records":feed})
            data,out = hub.run_steps(lambda:hub.port("records").notify("p"),
                lambda:OwnerInput(hub).post(1,"回查来信 R1"))
            self.assertEqual(BODY in str(data),bool(mapping))
            self.assertEqual(out["alerts"],0)
