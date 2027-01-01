"""Changing a grant while the owner's request is still outside a full inbox."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest

from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.ingress import LiveInbox


class WaitingControls(unittest.TestCase):
    def scenario(self, changed, initially_allowed):
        box = LiveInbox(capacity=1, reserve=0)
        tick = 0
        box.clock = lambda: tick
        notes = []
        specs = {key: MeterSpec(name, "余量", "箱", 100, 5, 1000)
                 for key, name in (("store", "库存台"), ("spare", "备货区"))}
        app = MeterSession(box, specs, warning_ranges={key: (6, 60) for key in specs},
                           receiver=lambda note: notes.append(note.text) is None)
        owner = MeterOwner(box)
        # Even the valid control must carry a nonzero grant through admission.
        app.allow_warning_edits("store", False)
        if initially_allowed:
            app.allow_warning_edits("store", True)
        app.open("store")  # Occupy the only slot until the real consumer starts.

        waiting = Event()
        wait = box._lock.wait

        def observe_wait(timeout=None):
            waiting.set()
            return wait(timeout)

        def produce():
            try:
                owner.post(1, "预警 store <= 17 箱", timeout=5)
                owner.post(2, "预警 store 查看", timeout=5)
            finally:
                box.close()

        box._lock.wait = observe_wait
        with ThreadPoolExecutor(max_workers=1) as pool:
            producer = pool.submit(produce)
            try:
                self.assertTrue(waiting.wait(3), "producer never waited for capacity")
                # read_boundary must reacquire the condition released by wait().
                self.assertEqual(len(box.read_boundary()[1]), 1)
                self.assertFalse(producer.done())
                app.allow_warning_edits(changed, False)
                app.allow_warning_edits(changed, True)
                tick = 1  # Exercise the event copy on delayed admission.
                result = app.run(None, max_calls=0)
                producer.result(timeout=5)
            finally:
                box.close()
                box._lock.wait = wait

        self.assertEqual(box.status()["max_admission_ms"], 1)
        self.assertEqual((result["received"], result["calls"]), (3, 0))
        self.assertEqual(len(notes), 2)
        return notes

    def test_waiting_edit_cannot_use_a_new_grant(self):
        for allowed in (True, False):
            with self.subTest(initially_allowed=allowed):
                reply, readback = self.scenario("store", allowed)
                self.assertIn("未变", reply)
                self.assertIn("未设置", readback)

    def test_unrelated_grant_does_not_expire_a_waiting_edit(self):
        reply, readback = self.scenario("spare", True)
        self.assertIn("不超过 17 箱", reply)
        self.assertIn("不超过 17 箱", readback)
