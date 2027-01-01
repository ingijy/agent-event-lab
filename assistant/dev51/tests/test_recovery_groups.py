"""A turn, a changed member and unrelated work during a grouped recovery."""
from dataclasses import replace
from threading import Event, Thread
import unittest

from eventlab import replay
from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.hub import EventHub, Feed
from eventlab.owner import OwnerInput
from eventlab.session import MailCorrections, Session

OPEN = Assignment(1, "u", "active", "相同的旧正文", push=True)
CLOSED = Assignment(2, None, "cancelled", "不应带回的正文", invalidate=True)
MUTE, ENABLE = "暂停事项提醒", "恢复全部事项提醒"


class Queue(AssignmentInbox):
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


class Desk:
    def __init__(self, size=8, *, on_write=None, on_check=None):
        self.rows = {str(i): OPEN for i in range(1, size + 1)}
        self.notes = []

        def current(key):
            if on_check and self.box.now >= 300:
                on_check(self, key)
            return self.rows[key]

        def receive(note):
            self.notes.append(note)
            if on_write:
                return on_write(self, note)
            return True

        self.box = Queue("u", {"rack": current})
        self.owner = OwnerInput(self.box)
        self.port = self.box.tasks("rack")
        self.app = Session(self.box, work="local", window=20, receiver=receive,
                           capture=True, track_mail=True, group_resume=True)
        for key in self.rows:
            self.port.notify(key)

        def changes():
            for key in self.rows:
                self.rows[key] = CLOSED
                self.port.notify(key)

        self.box.steps = [(100, lambda: self.owner.work(1, MUTE)), (150, changes),
                          (300, lambda: self.owner.work(2, ENABLE))]

    def revoke(self, key):
        self.rows[key] = replace(CLOSED, revision=3, invalidate=False)

    def run(self):
        result = self.app.run(None, max_calls=0)
        self.capture = replay.snapshot(self.app)
        if replay.verify(*self.capture) != result:
            raise AssertionError("replay differs")
        return [n for n in self.notes if n.kind == "push" and n.label == "更正"]



class GroupResume(unittest.TestCase):
    def test_first_group_refill_and_check_each_one_again(self):
        seen=[]
        def check(d,key):
            if key == "9" and not seen:
                seen.append(key)
                d.revoke("1")
        d = Desk(10,on_check=check)
        # Refuse on first observation of the cancelled row, before the resume.
        def replace_second():
            d.rows.update({k:(replace(CLOSED, invalidate=False) if k=="2" else CLOSED) for k in d.rows})
            for key in d.rows:
                d.port.notify(key)
        d.box.steps[1]=(150,replace_second)
        notes=d.run()
        self.assertEqual(seen,["9"])
        self.assertEqual(notes[0].references,tuple(f"R{k}" for k in range(3,10)))
        self.assertEqual(notes[1].reference,"R10")
        self.assertTrue(d.capture[1]["group_resume"])
        broken=dict(d.capture[1])
        del broken["group_resume"]
        with self.assertRaises(ValueError):
            replay.verify(d.capture[0],broken)

    def test_new_owner_pause_preempts_even_first_group(self):
        once=[]
        def check(d,key):
            if key == "6" and not once:
                once.append(d.owner.work(3,MUTE))
        d=Desk(on_check=check)
        d.box.steps.append((400,lambda:d.owner.work(4,ENABLE)))
        notices=d.run()
        self.assertEqual([n.at for n in notices],[400])
        self.assertEqual(len(notices[0].references),8)

    def test_restored_work_beats_a_pending_stop(self):
        once=[]
        def check(d,key):
            if key == "7" and not once:
                once.append(key)
                d.rows["3"]=replace(OPEN,revision=3,text="仍需操作")
                d.port.notify("3")
        d=Desk(on_check=check)
        notes=d.run()
        self.assertEqual(len(notes),1)
        self.assertEqual(notes[0].references,tuple(f"R{k}" for k in range(1,9) if k!=3))
        self.assertTrue(any("仍需操作" in n.text for n in d.notes if n.kind=="push"))

    def test_only_unrelated_ordinary_assignment_can_wait(self):
        for urgent in (False,True):
            with self.subTest(urgent=urgent):
                once, observed=[],[]
                def check(d,key):
                    observed.append(key)
                    if key == "7" and not once:
                        once.append(key)
                        d.rows["extra"]=replace(OPEN,text="新增分派",urgent=urgent)
                        d.port.notify("extra")
                d=Desk(on_check=check)
                notes=d.run()
                self.assertEqual(len(notes),1)
                self.assertEqual(len(notes[0].references),8)
                pushes=[n for n in d.notes if n.kind=="push" and n.at>=300]
                self.assertEqual(len(pushes),2)
                self.assertEqual("新增分派" in pushes[0].text,urgent)
                self.assertEqual(observed.count("1"),3 if urgent else 2)

    def test_refusal_does_not_consume_numbers(self):
        d=Desk(on_write=lambda _,n:type(n) is not MailCorrections)
        with self.assertRaises(OSError):
            d.run()
        self.assertEqual(len(d.app.work.shown),8)
        self.assertEqual(len(d.app.state.changes.shown),8)


class IndependentObservations(unittest.TestCase):
    def test_slow_input_does_not_block_other_active_subject(self):
        entered, release, read = Event(), Event(), Event()
        trace, errors = [], []
        def delayed(key):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test gate")
            return dict(version=1,text="慢来源",participants=["u"])
        def ordinary(key):
            trace.append(key)
            return dict(version=1,text="早已生效",participants=["u"])
        def permit(*args):
            return True
        box=EventHub("u",{"slow":Feed(delayed,permit),"other":Feed(ordinary,permit)})
        box.port("other").notify("one")
        event=box.pop_due(box.clock())
        self.assertEqual(trace,["one","one"])
        def slow():
            try:
                box.port("slow").notify("two")
            except Exception as e:
                errors.append(e)
        def check():
            if box._check(event.key,event.seq,"push"):
                read.set()
        a=Thread(target=slow)
        b=Thread(target=check)
        a.start()
        try:
            self.assertTrue(entered.wait(2))
            b.start()
            self.assertTrue(read.wait(2))
        finally:
            release.set()
            a.join(5)
            if b.ident is not None:
                b.join(5)
        self.assertEqual(errors,[])
        self.assertEqual(trace,["one","one","one"])

    def test_change_at_admission_blocks_stale_projection(self):
        issued=[]
        def update(key):
            issued.append(key)
            return dict(version=len(issued),text="已换人",participants=["u"] if len(issued)==1 else ["v"])
        hub=EventHub("u",{"series":Feed(update,lambda *a:True)})
        result,=hub.port("series").notify("k")
        self.assertEqual(result.status,"unresolved")
        self.assertIsNone(hub.pop_due(hub.clock()))
