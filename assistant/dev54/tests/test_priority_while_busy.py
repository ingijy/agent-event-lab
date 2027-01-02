"""A local change can finish the current preview while the only slot is busy."""
from threading import Event
import unittest

from eventlab.model import Reply
from eventlab.owner import OwnerInput
from eventlab.session import Session, Source
from test_group_review import Clock


def pending(*, slots=1, queued=False, denied=False, edited=False, fail=False):
    window, showed = Event(), Event()

    class Held(Clock):
        def pause(self, active, deadline):
            if self.now >= 2000 and active and deadline is None:
                window.set()
            return super().pause(active, deadline)

    box = Held()
    group = Source(box, "group")
    owner = OwnerInput(box)
    seen, ready, calls = [], [], []

    def receive(m):
        seen.append(m)
        if m.kind == "preview":
            showed.set()
        return True

    def model(job):
        calls.append((job.kind, job.messages()))
        try:
            if queued:
                ready.append(window.wait(1.5))
            if edited:
                group.post("p", 2, "通道已改为其他班次。")
            owner.post(2, "群聊预览先看「R67」")
            ready.append(showed.wait(1.5))
        finally:
            box.close()
        if fail:
            raise TimeoutError("no final usage")
        text = "例子" if queued else '{"pick":4}'
        return Reply(text, usage=(53, 7), finish_reason="stop")

    def grant(key, seq, why):
        return key != "hidden" and (key != "p" or why == "preview" and not denied)

    group.post("p", 1, "R67 后台通行已开放")
    group.post("hidden", 1, "R67 禁止公开")
    for n in range(12):
        group.post(f"rest{n}", 1, f"无关信息 {n}")
    if queued:
        owner.post(1, "请简述平行线的定义")
    session = Session(box, slots=slots, receiver=receive, group_review=grant)
    session.run(model, max_calls=3)
    return [m.text for m in seen if m.kind == "preview"], ready, calls, session.usage()


class PriorityWhileBusyTests(unittest.TestCase):
    def test_active_slot_cannot_prevent_an_authorized_local_selection(self):
        for slots in (1, 2):
            for mode in ("normal", "denied", "edited", "fail"):
                with self.subTest(slots=slots, mode=mode):
                    notes, ready, calls, usage = pending(slots=slots, denied=mode == "denied",
                                                         edited=mode == "edited", fail=mode == "fail")
                    self.assertEqual(ready, [True])
                    self.assertEqual([x for x, _ in calls], ["digest"])
                    self.assertNotIn("R67", str(calls))
                    self.assertNotIn("禁止公开", str(notes))
                    self.assertNotIn("先核对", str(notes))
                    self.assertEqual(len(notes), 2 if mode == "edited" else 1)
                    self.assertEqual("后台通行" in notes[0], mode not in ("denied", "edited"))
                    if mode == "edited":
                        self.assertIn("其他班次", notes[1])
                    self.assertEqual(usage["calls"], 1)
                    self.assertEqual(usage["total"], None if mode == "fail" else 60)

    def test_waiting_for_a_seat_becomes_local_and_never_starts(self):
        notes, ready, calls, usage = pending(queued=True)
        self.assertEqual(ready, [True, True])
        self.assertEqual([x for x, _ in calls], ["chat"])
        self.assertNotIn("R67", str(calls))
        self.assertEqual(len(notes), 1)
        self.assertIn("后台通行", notes[0])
        self.assertNotIn("禁止公开", notes[0])
        self.assertEqual(usage["total"], 60)
