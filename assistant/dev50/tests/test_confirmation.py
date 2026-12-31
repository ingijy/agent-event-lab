"""Only a visible local write can opt into delayed transport confirmation."""
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event, get_ident
import unittest

from eventlab import replay
from eventlab.ingress import LiveInbox
from eventlab.session import OwnerInput, Session, Written


class TestTransport(unittest.TestCase):
    def _inbox(self, count=1):
        box = LiveInbox()
        owner = OwnerInput(box)
        for seq in range(1, count+1):
            owner.post(seq, "/查")
        box.close()
        return box

    def test_later_question_visible_during_confirmation_and_replayed(self):
        box = LiveInbox()
        owner = OwnerInput(box)
        wrote = Event()
        second = Event()
        seen = []
        ack = Future()
        states = []
        def terminal(note):
            seen.append((get_ident(), note))
            if note.kind == "answer":
                if not wrote.is_set():
                    wrote.set()
                    return Written(ack)
                states.append((app.summary()["answers"], app.confirmation_status()))
                second.set()
            return True
        app = Session(box, receiver=terminal, capture=True)
        with ThreadPoolExecutor(1) as pool:
            run = pool.submit(app.run, None, max_calls=0)
            try:
                owner.post(1, "/查")
                self.assertTrue(wrote.wait(3))
                owner.post(2, "/查")
                self.assertTrue(second.wait(3))
                box.close()
                self.assertFalse(run.done())
            finally:
                box.close()
                ack.set_result(True)
            count = run.result(3)
        self.assertEqual(len({thread for thread, _ in seen}), 1)
        self.assertEqual([n.origin for _,n in seen if n.kind == "answer"], [("manual",1),("manual",2)])
        self.assertEqual(states[0][0], 0)
        self.assertEqual(states[0][1]["pending"], 1)
        self.assertEqual(count["answers"], 2)
        self.assertEqual(count["visible"], len(seen))
        self.assertEqual(app.usage()["calls"], 0)
        _, audit = replay.snapshot(app)
        self.assertEqual(audit["summary"], count)

    def test_out_of_order_and_capture(self):
        a, b = Future(), Future()
        answers = []
        def terminal(note):
            if note.kind != "answer":
                return True
            answers.append(note.origin)
            if len(answers) == 1:
                return Written(a)
            if len(answers) == 2:
                return Written(b)
            b.set_result(True)
            a.set_result(True)
            return True
        app = Session(self._inbox(3), receiver=terminal, capture=True)
        report = app.run(None, max_calls=0)
        self.assertEqual(report["answers"], 3)
        self.assertEqual(app.confirmation_status(), dict(confirmed=report["visible"], pending=0, failed=0))
        self.assertEqual(answers, [("manual",1),("manual",2),("manual",3)])
        replay.snapshot(app)

    def test_false_cancelled_failed_and_non_boolean_not_confirmed(self):
        for mode in ("cancel", "error", "false", "non_bool"):
            with self.subTest(mode=mode):
                ack = Future()
                if mode == "cancel":
                    ack.cancel()
                elif mode == "error":
                    ack.set_exception(RuntimeError("external error details"))
                else:
                    ack.set_result(False if mode == "false" else 1)
                app = Session(self._inbox(), capture=True, receiver=lambda n:
                              Written(ack) if n.kind == "answer" else True)
                with self.assertRaises(OSError) as caught:
                    app.run(None, max_calls=0)
                self.assertNotIn("external error details", str(caught.exception))
                self.assertEqual(app.confirmation_status()["failed"], 1)
                self.assertEqual(app.summary()["answers"], 0)
                with self.assertRaises(ValueError):
                    replay.snapshot(app)

    def test_idle_open_source_wakes_for_cancellation(self):
        ack, shown = Future(), Event()
        box = LiveInbox()
        def terminal(note):
            if note.kind == "answer":
                shown.set()
                return Written(ack)
            return True
        app = Session(box, receiver=terminal, confirmation_timeout_ms=30000)
        with ThreadPoolExecutor(1) as pool:
            run = pool.submit(app.run, None, max_calls=0)
            try:
                OwnerInput(box).post(1, "/查")
                self.assertTrue(shown.wait(3))
                self.assertTrue(ack.cancel())
                with self.assertRaisesRegex(OSError, "未能确认"):
                    run.result(3)
            finally:
                box.close()
        self.assertEqual(app.summary()["answers"], 0)

    def test_expired_write_cannot_succeed_later(self):
        ack = Future()
        app = Session(self._inbox(), confirmation_timeout_ms=25, capture=True,
                      receiver=lambda n: Written(ack) if n.kind == "answer" else True)
        with self.assertRaises(TimeoutError):
            app.run(None, max_calls=0)
        self.assertFalse(ack.cancelled())
        ack.set_result(True)
        self.assertEqual(app.summary()["answers"], 0)
        self.assertEqual(app.confirmation_status()["failed"], 1)
        with self.assertRaises(ValueError):
            replay.snapshot(app)

    def test_each_write_requires_its_own_ack(self):
        ack = Future()
        ack.set_result(True)
        app = Session(self._inbox(2), receiver=lambda n: Written(ack) if n.kind == "answer" else True)
        with self.assertRaisesRegex(OSError, "复用"):
            app.run(None, max_calls=0)
        self.assertEqual(app.summary()["answers"], 1)

    def test_at_capacity_not_sent_or_acknowledged(self):
        outstanding = Future()
        seen = []
        def receive(n):
            seen.append(n)
            return Written(outstanding)
        app = Session(self._inbox(), receiver=receive, max_unconfirmed=1,
                      confirmation_timeout_ms=120)
        with self.assertRaises(BufferError):
            app.run(None, max_calls=0)
        self.assertEqual(len(seen), 1)
        self.assertEqual(app.summary()["visible"], 0)
        self.assertEqual(app.confirmation_status(), dict(confirmed=0, pending=0, failed=1))
        # The host still owns the unresolved transport and may close it.
        self.assertTrue(outstanding.cancel())

    def test_plain_future_or_enqueued_is_never_success(self):
        for invalid in (Future(), False, 1, None):
            with self.subTest(kind=type(invalid)):
                app = Session(self._inbox(), receiver=lambda n: invalid)
                with self.assertRaises(OSError):
                    app.run(None, max_calls=0)
                self.assertEqual(app.summary()["visible"], 0)
        with self.assertRaises(TypeError):
            Written(True)
        for options in (dict(max_unconfirmed=True),dict(max_unconfirmed=0),
                        dict(confirmation_timeout_ms=False),dict(confirmation_timeout_ms=60001)):
            with self.assertRaises(ValueError):
                Session(self._inbox(),**options)


if __name__ == "__main__":
    unittest.main()
