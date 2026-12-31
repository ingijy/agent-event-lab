"""Public interface: only facts and permissions enter, inspect receiver-acknowledged output."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest

from eventlab import replay
from eventlab.hub import EventHub, Feed, Watch
from eventlab.session import Session, OwnerInput


def access(*_):
    return True


def receive(hub, *, capture=True, mode="local"):
    notes = []
    hub.close()
    app = Session(hub, track_mail=True, work=mode, window=6, capture=capture,
                  receiver=lambda note:notes.append(note) is None)
    summary = app.run(None,max_calls=0)
    if capture:
        assert replay.verify(*replay.snapshot(app)) == summary
    return notes


class Fixed(EventHub):
    now = 0

    def clock(self):
        return self.now


class TestContracts(unittest.TestCase):
    def test_current_participants_minus_completed_and_no_label_authority(self):
        rows = {"a": {"ver":1, "who":["a","b"], "signed":["a"], "title":"required",
                      "urgent":True, "push":True, "read":True, "due":1, "participants":["c"]}}
        for person in ("a","b","c"):
            for restrict in (False,True):
                feed = Feed(rows.get,access,columns={"version":"ver","text":"title",
                           "participants":"who","completed_by":"signed"})
                hub = EventHub(person,{"s":feed})
                if restrict:OwnerInput(hub).work(1,"只提醒急事")
                hub.port("s").notify("a")
                notes = receive(hub)
                self.assertEqual([n.kind for n in notes if n.kind=="push"],
                                 ["push"] if person=="b" and not restrict else [])

    def test_notifications_and_batch_refresh_share_identity_and_policy(self):
        for refresh in (False,True):
            table = {"n":dict(version=1,text="ask",participants="x",requires=[["b","n"]])}
            parent = {"n":dict(version=1,participants=["y","z"],text="hidden",completed_by=["y"])}
            box = EventHub("x",{"a":Feed(table.get,access),"b":Feed(parent.get,access)})
            def put(name):
                port=box.port(name)
                return port.refresh(["n","n"]) if refresh else port.notify("n")
            self.assertEqual(put("a")[0].issue,"unconfirmed")
            self.assertTrue(box.issues())
            put("b")
            self.assertEqual(box.issues(),())
            OwnerInput(box).work(1,"待办")
            parent["n"]=dict(parent["n"],version=2,completed_by=["y","z"])
            self.assertEqual(put("b")[-1].status,"active")
            self.assertEqual(put("b")[-1].status,"unchanged")
            notes=receive(box)
            self.assertNotIn("hidden",str(notes))
            self.assertEqual(len([n for n in notes if "ask" in n.text]),1)

    def test_live_parent_change_revokes_read_without_new_signal(self):
        for change in ("permission","reopen","lost"):
            rows={"a":dict(version=1,text="child",participants=["x"],requires=[["s","z"]]),
                  "z":dict(version=1,state="done")}
            access_state={"can":True}
            def permit(person,key,rev,purpose):
                return purpose!="status" or access_state["can"]
            hub=EventHub("x",{"s":Feed(rows.get,permit)})
            hub.port("s").refresh(["a","z"])
            if change=="permission":access_state["can"]=False
            if change=="reopen":rows["z"]=dict(version=2,state="open",participants="y",text="next")
            if change=="lost":rows.pop("z")
            OwnerInput(hub).work(1,"待办")
            notes=receive(hub)
            self.assertNotIn("child",str(notes))
            self.assertIn("不完整",str(notes))

    def test_conflict_quarantined_until_higher_version(self):
        rows={"a":dict(version=2,participants=["x"],text="one")}
        hub=EventHub("x",{"f":Feed(rows.get,access)})
        send=hub.port("f").notify
        send("a")
        for rev,text,err in ((1,"one","rollback"),(2,"two","conflict"),(2,"one","conflict")):
            rows["a"].update(version=rev,text=text)
            self.assertEqual(send("a")[0].issue,err)
        rows["a"].update(version=3,text="new")
        send("a")
        notes=receive(hub)
        self.assertEqual(len(notes),1)
        self.assertIn("new",notes[0].text)

    def test_watch_uses_transitions_and_checks_sources(self):
        for raw,want in (([1,2,3],0),([9,8,7],1),([9,2],0)):
            rows={}
            hub=EventHub("x",{"s":Feed(rows.get,access)},watches={"s":Watch(">",5,"units")},
                         public_rules=("s",))
            for ver,num in enumerate(raw,1):
                rows["q"]=dict(version=ver,value=num)
                result=hub.port("s").notify("q")
                if ver>1 and min(raw)>5:self.assertEqual(result[0].status,"unchanged")
            notes=receive(hub)
            self.assertEqual(len(notes),want)
            if want:
                self.assertIn("units > 5",notes[0].text)
                self.assertNotIn("经办",notes[0].text)
                self.assertNotIn("来信",notes[0].text)

    def test_schema_errors_do_not_become_an_alert_or_all_clear(self):
        rows={"a":dict(version=1,text="untrusted",action="alert",urgent=True),
              "b":dict(version=1,participants=["x"],text="wrong",due=True),
              "c":dict(version=2,text="x",participants=["x"],state="unknown"),
              "d":dict(version=1,participants=["x"],text="ok")}
        hub=EventHub("x",{"s":Feed(rows.get,access)})
        states=hub.port("s").refresh(rows)
        self.assertEqual([s.status for s in states],["unresolved"]*3+["active"])
        self.assertEqual(len(hub.issues()),3)
        notes=receive(hub)
        self.assertEqual(len(notes),1)
        self.assertIn("ok",notes[0].text)

    def test_unknown_audience_is_not_mistaken_for_waiting_or_done(self):
        for read in (True,False):
            row=dict(version=1,text="不得显示的原文")
            hub=EventHub("x",{"s":Feed(lambda k:row, lambda p,k,v,why:read)})
            self.assertEqual(hub.port("s").notify("a")[0].issue,"unknown_audience")
            OwnerInput(hub).work(1,"查看待办")
            notes=receive(hub)
            self.assertEqual("无法确认经办人" in str(notes),read)
            self.assertNotIn("不得显示的原文",str(notes))
            self.assertNotIn("不用处理",str(notes))
            self.assertFalse(any(n.kind=="push" for n in notes))

    def test_no_stale_coverage_and_no_status_as_a_task(self):
        row=dict(version=1,text="hidden")
        parent=Feed(lambda k:{"stamp":1,"condition":"open"},access,columns={"version":"stamp","state":"condition"})
        hub=EventHub("x",{"s":Feed(lambda k:row,access),"t":parent})
        hub.port("s").notify("a")
        self.assertEqual(hub.port("t").notify("a")[0].status,"inactive")
        row.update(version=2,state="done")
        hub.port("s").notify("a")
        OwnerInput(hub).work(1,"查看待办")
        self.assertEqual(hub.issues(),())
        notes=receive(hub)
        self.assertNotIn("无法确认经办人",str(notes))
        self.assertNotIn("hidden",str(notes))

    def test_access_is_per_use_and_never_derived_from_untrusted_text(self):
        for allowed, kinds in [({"read"},["answer"]),({"push"},["push"]),(set(),[])]:
            row={"version":1,"participants":["x"],"text":"secret","read":True,"push":True}
            hub=EventHub("x",{"s":Feed(lambda _:row,lambda u,k,v,p:p in allowed)})
            hub.port("s").notify("q")
            OwnerInput(hub).work(1,"查看待办")
            self.assertEqual([n.kind for n in receive(hub)if "secret"in n.text],kinds)

    def test_nonboolean_access_must_not_grant(self):
        row={"version":1,"participants":["x"],"text":"hidden"}
        hub=EventHub("x",{"s":Feed(lambda _:row,lambda *_:1)})
        hub.port("s").notify("x")
        self.assertEqual(receive(hub),[])

    def test_business_time_independent_of_notifications(self):
        row=dict(version=1,text="item",participants=["x"],start=100,due=800,until=900)
        hub=Fixed("x",{"s":Feed(lambda k:row,access)},lead_ms=200)
        hub.port("s").notify("a")
        self.assertEqual(hub.deadline(),100)
        hub.now=100
        hub.advance()
        self.assertEqual(hub.deadline(),600)
        hub.now=600
        hub.advance()
        self.assertEqual(hub.deadline(),900)
        hub.now=900
        hub.advance()
        self.assertIsNone(hub.deadline())
        hub.now=901
        self.assertFalse(hub.issues())
        # The real-clock test below covers visible writes.

    def test_due_time_wakes_without_new_input_and_expiry_corrects(self):
        rows={}
        hub=EventHub("x",{"s":Feed(rows.get,access)},lead_ms=150)
        notes=[]
        signal=Event()
        def display(n):
            notes.append(n)
            if getattr(n,"mail_status","")=="unavailable":signal.set()
            return True
        app=Session(hub,work="local",track_mail=True,receiver=display,window=6,capture=True)
        with ThreadPoolExecutor(1) as runner:
            f=runner.submit(app.run,None,max_calls=0)
            try:
                OwnerInput(hub).work(1,"只提醒急事")
                start=hub.clock()
                rows["a"]=dict(version=1,text="item",participants=["x"],due=start+350,until=start+480)
                hub.port("s").notify("a")
                self.assertTrue(signal.wait(4),str(notes))
            finally:hub.close()
            summary=f.result(6)
        visible=[n for n in notes if n.kind=="push"]
        self.assertEqual(len(visible),2)
        self.assertTrue(start+200<=visible[0].at<start+480)
        self.assertEqual(visible[0].mail_status,"current")
        self.assertEqual(visible[1].mail_status,"unavailable")
        self.assertEqual(replay.verify(*replay.snapshot(app)),summary)

    def test_unknown_aliases_and_malformed_input(self):
        with self.assertRaises(ValueError):Feed(lambda _:None,access,columns={"remind":"q"})
        with self.assertRaises(ValueError):Watch(">",float("nan"),"test")
        with self.assertRaises(ValueError):Watch(">",False,"test")
        hub=EventHub("x",{"s":Feed(lambda _:None,access)})
        with self.assertRaises(ValueError):hub.port("other")
        with self.assertRaises(ValueError):hub.port("s").refresh("a")
        with self.assertRaises(ValueError):hub.mailbox("s")
        self.assertEqual(hub.port("s").notify("id")[0].status,"unresolved")

    def test_finished_prerequisite_has_its_own_validity_interval(self):
        rows={"a":dict(version=1,text="current",participants="x",requires=[["s","p"]]),
              "p":dict(version=1,state="done",start=50,until=90)}
        box=Fixed("x",{"s":Feed(rows.get,access)})
        port=box.port("s")
        self.assertEqual(port.refresh(("p","a"))[-1].status,"inactive")
        self.assertEqual(box.deadline(),50)
        box.now=50
        self.assertEqual(box.advance()[0].status,"active")
        self.assertEqual(box.deadline(),90)
        box.now=90
        self.assertEqual(box.advance()[0].issue,"prerequisite_expired")
        self.assertIsNone(box.deadline())
        rows["p"]=dict(version=2,state="done",until=170)
        self.assertEqual(port.notify("p")[-1].status,"active")
        self.assertEqual(box.deadline(),170)
        self.assertEqual(box.issues(),())

    def test_unverified_prerequisite_suspends_only_a_confirmed_receipt(self):
        # Three ways to lose evidence. No hidden body or parent status reaches the user.
        for outage, route in (("permission","notify"),("missing","refresh"),
                              ("hidden_cancel","refresh"),("check_error","notify")):
            with self.subTest(outage=outage):
                rows = {"x":dict(version=1,text="visible task",participants="a",requires=[["s","p"]]),
                        "p":dict(version=1,state="done",text="private fact")}
                state = {"status":True}

                def permit(person, item, ver, use):
                    if use=="status" and not state["status"]:
                        if outage=="check_error":
                            raise OSError("private detail")
                        return False
                    return True

                hub = EventHub("a", {"s":Feed(rows.get, permit)})
                port = hub.port("s")
                sent, retired, renewed = Event(), Event(), Event()
                notes = []
                def deliver(note):
                    notes.append(note)
                    if note.kind=="push":
                        if "暂时无法核实" in note.text:
                            retired.set()
                        elif "visible task" in note.text:
                            (renewed if sent.is_set() else sent).set()
                    return True

                update = port.notify if route=="notify" else lambda key: port.refresh([key])
                app = Session(hub, work="local", receiver=deliver, track_mail=True,
                              capture=True, window=10)
                with ThreadPoolExecutor(1) as worker:
                    end = worker.submit(app.run, None, max_calls=0)
                    try:
                        port.refresh(["p","x"])
                        self.assertTrue(sent.wait(2))
                        state["status"] = False
                        if outage=="missing":
                            del rows["p"]
                        if outage=="hidden_cancel":
                            rows["p"] = {"version":2,"state":"cancelled","text":"private fact"}
                        self.assertEqual(update("p")[-1].status, "unresolved")
                        self.assertTrue(retired.wait(2))
                        self.assertTrue(hub.issues())
                        update("p")
                        state["status"] = True
                        rows["p"] = dict(version=3 if outage=="hidden_cancel" else 1,
                                          state="done",text="private fact")
                        update("p")
                        self.assertTrue(renewed.wait(2))
                        update("p")
                        OwnerInput(hub).work(1,"R1")
                    finally:
                        hub.close()
                    summary = end.result(4)
                seen = [n for n in notes if n.kind=="push"]
                self.assertEqual([n.reference for n in seen], ["R1","R1","R2"])
                self.assertEqual(seen[1].mail_status, "unavailable")
                self.assertNotIn("撤回", seen[1].text)
                self.assertNotIn("visible task", seen[1].text)
                self.assertNotIn("private", str(notes))
                self.assertNotIn("visible task", str(notes[3:]))
                self.assertEqual(hub.issues(), ())
                self.assertEqual(replay.verify(*replay.snapshot(app)),summary)

    def test_unverified_does_not_borrow_invalidation_right_or_reveal_new_items(self):
        for initial, allow_warning in ((True,False),(False,True)):
            with self.subTest(initial=initial):
                rows = {"x":dict(version=1,text="do work",participants="a",requires=[["s","p"]]),
                        "p":dict(version=1,state="done",text="do not show")}
                access = {"status":initial, "invalidate":allow_warning}
                hub = EventHub("a", {"s":Feed(rows.get,lambda u,k,v,p:access.get(p,True))})
                first = Event()
                notes = []
                def deliver(n):
                    notes.append(n)
                    if n.kind=="push":
                        first.set()
                    return True
                app = Session(hub, receiver=deliver, work="local", track_mail=True, window=5)
                with ThreadPoolExecutor(1) as worker:
                    end = worker.submit(app.run,None,max_calls=0)
                    try:
                        hub.port("s").refresh(["p","x"])
                        if initial:
                            self.assertTrue(first.wait(2))
                        access["status"] = False
                        self.assertEqual(hub.port("s").notify("p")[-1].issue,"prerequisite_unverified")
                    finally:
                        hub.close()
                    result = end.result(4)
                self.assertEqual(result["alerts"], int(initial))
                self.assertNotIn("do not show", str(notes))

    def test_cancelled_prerequisite_retires_old_action_without_body(self):
        for grant in (True,False):
            rows={"x":dict(version=1,text="CONTENT",participants=["a"],requires=[["s","p"]]),
                  "p":dict(version=1,state="done",text="SECRET")}
            box=EventHub("a",{"s":Feed(rows.get,lambda u,k,v,why:grant or why!="invalidate")})
            ready=Event()
            notes=[]
            def deliver(n):
                notes.append(n)
                if n.kind=="push":ready.set()
                return True
            app=Session(box,work="local",track_mail=True,receiver=deliver,window=5,capture=True)
            with ThreadPoolExecutor(1) as runner:
                f=runner.submit(app.run,None,max_calls=0)
                try:
                    port=box.port("s")
                    port.refresh(["p","x"])
                    self.assertTrue(ready.wait(2))
                    rows["p"]=dict(version=2,state="cancelled")
                    self.assertEqual(port.notify("p")[-1].issue,"prerequisite_cancelled")
                    OwnerInput(box).work(1,"查看待办")
                finally:box.close()
                summary=f.result(5)
            self.assertEqual(summary["alerts"],2 if grant else 1)
            self.assertEqual(summary["answers"],0)
            self.assertNotIn("SECRET",str(notes))
            self.assertNotIn("CONTENT",str(notes[1:]))
            self.assertEqual(replay.verify(*replay.snapshot(app)),summary)

if __name__=="__main__":
    unittest.main()
