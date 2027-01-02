"""Failure after several visible writes. Only public Session methods and local stubs."""
from concurrent.futures import Future
from threading import Barrier, Event, Thread
import unittest

from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.session import OwnerInput, Session, Written


class TestReceiptDrain(unittest.TestCase):
    def inbox(self, count):
        box = LiveInbox()
        owner = OwnerInput(box)
        for seq in range(1, count + 1):
            owner.post(seq, "/查", timeout=0)
        return box

    def failure(self, app, model=None, calls=0):
        # A hung run and a product TimeoutError must not satisfy the same assertion.
        result = Future()

        def consume():
            try:
                app.run(model, max_calls=calls)
            except Exception as error:
                result.set_result(error)
            else:
                result.set_result(None)

        consumer = Thread(target=consume, daemon=True)
        consumer.start()
        consumer.join(6)
        self.assertFalse(consumer.is_alive(), "session did not exit within the test bound")
        error = result.result(timeout=0)
        self.assertIsNotNone(error, "a failed write was reported as success")
        return error

    def check_ledger(self, app, writes, answers, failures):
        # Echoes are real synchronous writes, never answers.
        confirmed = len(writes) - failures
        self.assertEqual(app.confirmation_status(),
                         dict(confirmed=confirmed, pending=0, failed=failures))
        self.assertEqual(app.summary()["visible"], confirmed)
        self.assertEqual(app.summary()["answers"], answers)
        self.assertEqual(len(writes), len({(n.kind, n.origin) for n in writes}),
                         "an already visible message was repeated")

    def test_rejected_first_preserved_while_second_expires(self):
        box = self.inbox(2)
        box.close()
        a, b = Future(), Future()
        writes = []

        def terminal(note):
            writes.append(note)
            if note.kind != "answer":
                return True
            if note.origin == ("manual", 1):
                return Written(a)
            # Both answers are visible. Fail the earlier one before returning
            # the later receipt. The host never completes b during run().
            a.set_result(False)
            return Written(b)

        app = Session(box, receiver=terminal, confirmation_timeout_ms=1000)
        error = self.failure(app)
        self.assertIs(type(error), OSError)  # TimeoutError is also an OSError.
        self.assertIn("未能确认", str(error))
        self.assertEqual([n.origin for n in writes if n.kind == "answer"],
                         [("manual", 1), ("manual", 2)])
        self.assertFalse(b.done(), "the host owns its confirmation future")
        before = app.confirmation_status()
        b.set_result(True)  # Too late. No retroactive success or second delivery.
        self.assertEqual(app.confirmation_status(), before)
        self.check_ledger(app, writes, answers=0, failures=2)

    def test_receiver_exception_keeps_identity_and_settles_prior_writes(self):
        box = self.inbox(3)
        box.close()
        a, b = Future(), Future()
        primary = RuntimeError("terminal disconnected before third answer was written")
        writes, attempts = [], []

        def terminal(note):
            if note.kind == "answer":
                attempts.append(note.origin)
                if note.origin == ("manual", 3):
                    # Both earlier receipts complete inside this callback, after
                    # the pre-write poll. The third answer never enters the sink.
                    b.set_exception(ValueError("secondary transport failure"))
                    a.set_result(True)
                    raise primary
            writes.append(note)
            if note.kind == "answer":
                return Written(a if note.origin == ("manual", 1) else b)
            return True

        app = Session(box, receiver=terminal, confirmation_timeout_ms=2000)
        error = self.failure(app)
        self.assertIs(error, primary)
        self.assertEqual(attempts, [("manual", 1), ("manual", 2), ("manual", 3)])
        self.assertEqual([n.origin for n in writes if n.kind == "answer"], attempts[:2])
        self.check_ledger(app, writes, answers=1, failures=1)

    def test_inflight_bill_without_publishing_the_aborted_answer(self):
        for other_usage in ((11, 7), None):
            with self.subTest(other_usage=other_usage):
                self.run_cost_case(other_usage)

    def run_cost_case(self, other_usage):
        box = self.inbox(1)
        OwnerInput(box, "alpha").post(1, "写一句描绘云朵的小诗。", timeout=0)
        OwnerInput(box, "beta").post(1, "给橘猫取一个名字。", timeout=0)
        box.close()
        both_started = Barrier(2, timeout=2)
        release = Event()
        local, failed = Future(), Future()
        jobs, writes = [], []

        def stub(job):
            port = job.events[0].key
            jobs.append(port)
            both_started.wait()
            if port == "alpha":
                return Reply("白云轻掠山巅。", usage=(17, 3), finish_reason="stop")
            if not release.wait(2):
                raise AssertionError("the first answer never released the second stub")
            return Reply("未投递的桩答复", usage=other_usage, finish_reason="stop")

        def terminal(note):
            writes.append(note)
            if note.kind != "answer":
                return True
            if note.origin == ("manual", 1):
                return Written(local)
            if note.origin == ("alpha", 1):
                # The first job has a bill. The second has started but cannot have
                # produced a result before this first write fails confirmation.
                local.set_result(True)
                failed.set_result(False)
                release.set()
                return Written(failed)
            return True  # Retain any erroneous delivery for the assertion below.

        app = Session(box, slots=2, receiver=terminal, confirmation_timeout_ms=4000)
        try:
            error = self.failure(app, stub, calls=2)
        finally:
            release.set()
        self.assertIs(type(error), OSError)
        self.assertIn("未能确认", str(error))
        self.assertCountEqual(jobs, ["alpha", "beta"])
        self.assertEqual([n.origin for n in writes if n.kind == "answer"],
                         [("manual", 1), ("alpha", 1)])
        self.assertFalse(any("未投递的桩答复" in n.text for n in writes))
        bill = app.usage()
        self.assertEqual((bill["calls"], app.summary()["calls"]), (2, 2))
        expected = (28, 10, 0, 38) if other_usage else (17, 3, 1, None)
        self.assertEqual((bill["known_input"], bill["known_output"], bill["unknown"], bill["total"]), expected)
        self.check_ledger(app, writes, answers=1, failures=1)


if __name__ == "__main__":
    unittest.main()
