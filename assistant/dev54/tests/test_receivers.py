"""Only confirmation waits may leave the foreground receiver."""
import unittest

from concurrent.futures import ThreadPoolExecutor
from threading import Event, get_ident

from eventlab.ingress import LiveInbox
from eventlab.session import OwnerInput, Session, Written
from eventlab.receivers import after_write


def verify(make_receiver):
    for final in (True, 1):  # A truthy integer must still fail.
        box = LiveInbox()
        owner = OwnerInput(box)
        for seq in (1, 2):
            owner.post(seq, "/查")
        box.close()
        second = Event()
        answers, waits = [], []

        visible = []

        def terminal(note):
            visible.append(note.text)
            return True

        def show(note, number):
            result = terminal(note)
            answers.append((note.origin, get_ident(), number))
            return result

        def wait_ack(number, seconds):
            waits.append((get_ident(), number))
            return final if second.wait(seconds) else False

        def receive(note):
            if note.kind != "answer":
                return terminal(note)
            if note.origin == ("manual", 1):
                return slow(note)
            result = show(note, None)
            assert session.confirmation_status()["pending"] == 1
            assert session.summary()["answers"] == 0
            second.set()
            return result

        with ThreadPoolExecutor(max_workers=1) as pool:
            slow = make_receiver(pool, show, wait_ack, capacity=1, io_timeout_ms=3000)
            session = Session(box, receiver=receive)
            try:
                session.run(None, max_calls=0)
            except OSError as exc:
                assert type(exc) is OSError and final is not True
            else:
                assert final is True
            finally:
                second.set()
        here = get_ident()
        assert len(visible)==4
        assert answers == [(("manual", 1), here, 1), (("manual", 2), here, None)]
        assert len(waits) == 1 and waits[0][0] != here and waits[0][1] == 1
        status = session.confirmation_status()
        assert status["pending"] == 0 and status["failed"] == int(final is not True)
        assert session.summary()["answers"] == 1 + int(final is True)


class ConfirmAfterWrite(unittest.TestCase):
    def test_second_answer_before_first_confirmation(self):
        verify(after_write)

    def test_no_deferred_delivery_or_wait_without_a_complete_write(self):
        waits = []
        with ThreadPoolExecutor(1) as pool:
            for status in (False, None, 1):
                def write(note, idx):
                    return status
                receive = after_write(pool, write, lambda *args: waits.append(args),
                                      capacity=1, io_timeout_ms=500)
                for _ in range(2):
                    with self.assertRaises(OSError):
                        receive("out")
        self.assertFalse(waits)

    def test_bounded_capacity_checked_before_writing(self):
        visible = []
        hold = Event()
        with ThreadPoolExecutor(1) as pool:
            receive = after_write(pool, lambda n, j: visible.append((n, j)) is None,
                                  lambda key, timeout: hold.wait(timeout),
                                  capacity=1, io_timeout_ms=2000)
            try:
                first = receive("active")
                with self.assertRaises(BufferError):
                    receive("would be late")
            finally:
                hold.set()
        self.assertIs(type(first), Written)
        self.assertIs(first.confirmation.result(), True)
        self.assertEqual(visible, [("active", 1)])

    def test_failed_pool_is_a_negative_ack_after_a_write(self):
        visible = []
        with ThreadPoolExecutor(1) as pool:
            receive = after_write(pool, lambda n, j: visible.append(n) is None,
                                  lambda j, seconds: True, capacity=1, io_timeout_ms=10)
        self.assertIs(receive("visible").confirmation.result(), False)
        self.assertEqual(visible, ["visible"])

    def test_each_confirmation_gets_one_number_and_a_deadline(self):
        def wait_ack(number, seconds):
            if number == 1:
                raise ValueError("transport failed")
            return 0 < seconds <= 5 and number == 2
        with ThreadPoolExecutor(2) as pool:
            receive = after_write(pool, lambda n, j: True, wait_ack,
                                  capacity=2, io_timeout_ms=5000)
            a = receive("first")
            b = receive("second")
        self.assertIs(a.confirmation.result(), False)
        self.assertIs(b.confirmation.result(), True)
