"""Only the trusted host can say that it has a new but unverified observation."""
import unittest
from eventlab import replay
from eventlab.hub import EventHub, Feed
from eventlab.session import Session
from test_access_receipts import Timeline


STATES = {"pending":"open", "verified":"done", "gap":"unverified"}


class ObservationGap(unittest.TestCase):
    def exercise(self, *, real=True, grant=True, route="notify", parent=False, seen=True):
        rows, arrivals, writes = {}, [], []
        secret = "系统内部原因"
        def permit(person, key, version, purpose):
            return (person == "li" and rows[key]["version"] == version and
                    (purpose != "invalidate" or (grant and key == "notice")))

        source = Feed(rows.get, permit, states=STATES)
        box = Timeline("li", {"factory": source})
        port = box.port("factory")
        task = dict(version=1, participants="li", text="放行包装", state="pending")
        dependency = dict(version=1, state="verified", text=secret)
        if parent:
            task["requires"] = [("factory", "stock")]
        target = "stock" if parent else "notice"

        def update(key, data):
            rows[key] = data
            emitted = port.notify(key) if route=="notify" else port.refresh([key])
            arrivals.append([(r.key,r.status,r.issue) for r in emitted])

        def receive(note):
            writes.append(note)
            return True

        gap = dict(version=2, participants="li", text=secret, state="gap" if real else "unlisted")
        ok = dict(dependency if parent else task, version=3)
        box.steps = []
        if seen:
            if parent:
                box.steps.append((0,lambda:update("stock",dependency)))
            box.steps.append((0,lambda:update("notice",task)))
        box.steps.extend([(100, lambda:update(target,gap)),(160,lambda:update(target,gap)),
                          (200,lambda:update(target,ok))])
        app = Session(box,window=20,work="local",track_mail=True,capture=True,receiver=receive)
        result = app.run(None,max_calls=0)
        self.assertEqual(result,replay.verify(*replay.snapshot(app)))
        self.assertEqual(result["calls"], 0)
        self.assertNotIn(secret, str(writes))
        self.assertNotIn(secret, str(app.events))
        self.assertFalse(box.issues())
        return arrivals, writes

    def test_new_trusted_gap_invalidates_only_a_displayed_action_with_live_permission(self):
        for entry in ("notify","refresh"):
            for parent in (False,True):
                for grant in (False,True):
                    with self.subTest(entry=entry,parent=parent,grant=grant):
                        actions,writes=self.exercise(route=entry,grant=grant,parent=parent)
                        alerts=[n for n in writes if n.label=="更正"]
                        self.assertEqual([n.at for n in alerts],[110] if grant else [],writes)
                        if grant:
                            self.assertEqual(alerts[0].reference,writes[0].reference)
                            self.assertIn("暂时无法核实", alerts[0].text)
                            self.assertNotRegex(alerts[0].text, "已完成|已取消|包装|已撤销|系统内部")
                        self.assertEqual([n.at for n in writes if "放行包装" in n.text],[10,210])
                        self.assertEqual(actions[-2][0],("stock" if parent else "notice","unresolved","source_unverified"))

    def test_no_permission_from_untrusted_or_undisclosed_information(self):
        actions,writes=self.exercise(seen=False)
        self.assertEqual([n.at for n in writes],[210])
        actions,writes=self.exercise(real=False)
        self.assertEqual(actions[-2][0][2],"missing_or_invalid")
        self.assertFalse(any(100<=n.at<200 for n in writes))

    def test_unknown_is_neither_done_nor_permission_to_start_dependents(self):
        rows={"p":dict(version=1,state="gap",text="隐藏",completed_by="li",participants="li"),
              "c":dict(version=1,state="pending",participants="li",text="不能放行",requires=[("a","p")])}
        box=EventHub("li",{"a":Feed(rows.get,lambda *a:True,states=STATES)})
        intake=box.port("a").refresh(("p","c"))
        self.assertEqual([r.issue for r in intake],["source_unverified","prerequisite_unverified"])
        notes=[]
        box.close()
        Session(box,work="local",track_mail=True,receiver=lambda n:notes.append(n) is None).run(None,max_calls=0)
        self.assertEqual(notes,[])

    def test_default_mapping_still_rejects_input_named_unverified(self):
        box=EventHub("li",{"a":Feed(lambda k:dict(version=1,state="unverified"),lambda *a:True)})
        self.assertEqual(box.port("a").notify("x")[0].issue,"missing_or_invalid")
