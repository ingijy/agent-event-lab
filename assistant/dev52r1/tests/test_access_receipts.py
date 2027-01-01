"""Granted access is not a second delivery. Compare permission and fact changes."""
import unittest

from eventlab import replay
from eventlab.hub import EventHub, Feed
from eventlab.owner import OwnerInput
from eventlab.session import Session


class Timeline(EventHub):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.steps and (deadline is None or self.steps[0][0] <= deadline):
            self.now, action = self.steps.pop(0)
            action()
        elif deadline is not None:
            self.now = max(self.now, deadline)
        else:
            self.close()


CHECK, READ, PUSH = ("invalidate",), ("read", "invalidate"), ("push", "invalidate")
ALL = READ + ("push",)


def observe(steps, *, owner_steps=(), start=ALL, entry="notify", work="local"):
    data, grants, writes, intake = {}, {}, [], []

    def allowed(person, key, version, purpose):
        return ((person, key, version) == ("lin", "same", data[key]["version"])
                and purpose in grants[key])

    box = Timeline("lin", {"shift": Feed(data.get, allowed)})
    owner = OwnerInput(box)
    src = box.port("shift")

    def put(rev, rights, who, text):
        grants["same"] = rights
        data["same"] = dict(version=rev, participants=(who,), text=text)
        result, = src.notify("same") if entry == "notify" else src.refresh(("same",))
        intake.append((box.clock(), result.status, result.issue))

    def receive(note):
        writes.append(dict(at=box.clock(), kind=note.kind, label=note.label, text=note.text,
                           ref=getattr(note, "reference", None), previous=getattr(note, "previous", None)))
        return True

    items = [(0, 1, start, "lin", "旧安排")] + list(steps)
    box.steps = [(t, lambda r=r:put(*r)) for t,*r in items]
    for n, (t, line) in enumerate(owner_steps, 1):
        box.steps.append((t, lambda n=n,line=line:owner.work(n,line)))
    box.steps.sort(key=lambda t:t[0])
    app = Session(box, window=20, work=work, track_mail=True, receiver=receive, capture=True)
    result = app.run(None,max_calls=0)
    saved = replay.snapshot(app)
    check = replay.verify(*saved)
    if (check != result or result["calls"] or any(r[1] == "unresolved" or r[2] for r in intake)):
        raise AssertionError((intake, writes))
    return writes


def same(at, rights):
    return at, 1, rights, "lin", "旧安排"


def moved(at=300, rights=CHECK):
    return at, 2, rights, "others", "改派私文"


class Access(unittest.TestCase):
    def visible(self, writes):
        self.assertNotIn("私文", str(writes))
        return [(n["at"], n["label"] == "更正", n["ref"]) for n in writes if n["kind"] == "push"]

    def test_returning_grant_is_not_new_information(self):
        for restored in (READ, PUSH, ALL):
            for entry in ("notify","refresh"):
                for work in ("local", None):
                    with self.subTest(restored=restored, entry=entry, work=work):
                        got = observe([same(100,CHECK), same(200,restored), moved()],
                                      entry=entry, work=work)
                        self.assertEqual(self.visible(got),[(10,False,"R1"),(310,True,"R1")],got)
                        self.assertNotIn("旧安排", got[-1]["text"])

    def test_two_cycles_and_live_denial(self):
        for grant in ((),CHECK):
            with self.subTest(grant=grant):
                got = observe([same(100,()), same(150,READ), same(200,CHECK), same(250,ALL),
                               moved(rights=grant)])
                self.assertEqual(self.visible(got),[(10,False,"R1")] + ([(310,True,"R1")] if grant else []),got)

    def test_slow_privilege_change_inside_coalescing_window(self):
        got = observe([same(100,CHECK),same(102,READ),moved(104)])
        self.assertEqual(self.visible(got),[(10,False,"R1"),(114,True,"R1")],got)

    def test_pausing_work_during_the_gap_does_not_cancel_the_receipt(self):
        got = observe([same(100,CHECK),same(200,READ),moved()],
                      owner_steps=((130,"暂停事项提醒"), (245,"恢复全部事项提醒")))
        self.assertEqual(self.visible(got),[(10,False,"R1"),(310,True,"R1")],got)

    def test_unseen_work_is_not_mistaken_for_a_receipt(self):
        got = observe([same(100,CHECK),same(200,ALL),moved()],start=READ)
        self.assertEqual(self.visible(got),[(210,False,"R2"),(310,True,"R2")],got)
        got = observe([same(100,CHECK),same(200,READ),moved()],start=READ)
        self.assertEqual(self.visible(got),[],got)

    def test_later_revision_with_different_instruction_replaces_the_right_reference(self):
        for step in ([(200,2,ALL,"lin","新安排")],
                     [(200,2,READ,"lin","新安排"),(203,2,ALL,"lin","新安排")]):
            with self.subTest(step=step):
                got = observe([same(100,CHECK),*step,(300,3,CHECK,"others","改派私文")])
                notices = [x for x in got if x["kind"] == "push"]
                self.assertNotIn("私文", str(got))
                self.assertEqual(len(notices),3,got)
                old,new,last = notices
                self.assertIn("新安排",new["text"])
                self.assertNotEqual(old["ref"],new["ref"])
                self.assertEqual(new["previous"],old["ref"],got)
                self.assertIn(old["ref"],new["text"])
                self.assertEqual((last["label"], last["ref"]),("更正",new["ref"]))


if __name__ == "__main__":
    unittest.main()
