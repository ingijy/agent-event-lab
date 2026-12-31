"""User-visible corrections and continued browsing, including standard playback."""
from dataclasses import replace
import unittest

from eventlab import replay
from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.hub import EventHub, Feed
from eventlab.owner import OwnerInput
from eventlab.session import Session


class ClockHub(EventHub):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.actions and (deadline is None or self.actions[0][0] <= deadline):
            self.now, deliver = self.actions.pop(0)
            deliver()
        elif deadline is not None:
            self.now = max(deadline,self.now)
        else:
            self.close()


class LiveRevisions(unittest.TestCase):
    def verify(self, box):
        seen = []
        session = Session(box, work="local", track_mail=True, window=100,
                          receiver=lambda n: seen.append(n) is None, capture=True)
        report = session.run(None,max_calls=0)
        self.assertEqual(replay.verify(*replay.snapshot(session)),report)
        self.assertEqual(report["calls"],0)
        return [n for n in seen if n.kind=="push"]

    def test_renewed_grant_is_not_an_automatic_retry(self):
        for mode in ("allow", "deny", "pause", "same", "pause_work"):
            with self.subTest(mode=mode):
                right, row = set(), {}
                def permit(who,key,v,p):
                    return who=="me" and v==row.get("version") and p in right
                box = ClockHub("me", {"desk":Feed(lambda k: dict(row), permit)})
                owner, port = OwnerInput(box),box.port("desk")
                def update(v,grants=()):
                    right.clear()
                    right.update(grants)
                    row.update(version=v,state="open" if v==1 else "cancelled",
                               text="请备料" if v==1 else "保密备注",participants=["me"])
                    port.notify("q")
                box.actions = [(0,lambda:update(1,("read","push"))),
                               (200,lambda:update(2))]
                if mode in ("pause","pause_work"):
                    def control(seq):
                        if mode=="pause":
                            owner.post(seq,"/停" if seq==1 else "/开")
                        else:
                            owner.work(seq,"暂停事项提醒" if seq==1 else "恢复全部事项提醒")
                    box.actions.extend([(300,lambda:control(1)),(340,lambda:control(2))])
                if mode=="same":
                    box.actions.append((400,lambda:right.add("invalidate")))
                else:
                    box.actions.append((400,lambda:update(3,() if mode=="deny" else ("invalidate",))))
                seen = self.verify(box)
                self.assertEqual([n.reference for n in seen],["R1","R1"] if mode=="allow" else ["R1"])
                self.assertNotIn("保密备注",str(seen))
                if mode=="allow":
                    self.assertEqual(seen[-1].mail_status,"unavailable")

    def test_follow_the_page_after_a_visible_record_is_completed(self):
        rows, seen = {}, []
        from threading import Timer
        box = AssignmentInbox("mei", {"yard": rows.get})
        owner, port = OwnerInput(box, "desk"),box.tasks("yard")
        def receive(n):
            if n.kind=="answer":
                seen.append(n.reference)
            if n.kind=="notice" and "查看待办 2" in n.text:
                rows["e"] = replace(rows["e"],revision=2,state="done")
                port.notify("e")
                owner.work(2,"查看待办 2")
                box.close()
            return True
        for key in "abcde":
            rows[key] = Assignment(1,"mei","active","货位 "+key,read=True)
            port.notify(key)
        owner.work(1,"查看待办")
        session = Session(box,receiver=receive,work="local",track_mail=True,capture=True)
        guard = Timer(4,box.close)
        guard.start()
        try:
            report = session.run(None,max_calls=0)
        finally:
            guard.cancel()
            guard.join()
        self.assertEqual(replay.verify(*replay.snapshot(session)),report)
        self.assertEqual(seen,["R5","R4","R3","R2","R1"])
