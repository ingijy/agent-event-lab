"""Small admission races. The only private dependency is the inbox condition used to order waits."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from io import StringIO
from threading import Barrier, Event
import unittest
from unittest.mock import patch

from eventlab.ingress import LiveInbox
from eventlab.live import WorkshopInbox, console_input
from eventlab.session import OwnerInput, Session, Source


STATUS = "现在的提醒设置是什么？"
RESUME = "恢复全部提醒"


def observe_wait(box, reached):
    wait = box._lock.wait

    def observed(timeout=None):
        reached.set()
        return wait(timeout)

    return patch.object(box._lock, "wait", observed)


def finish(box):
    box.close()
    notes = []
    summary = Session(box, receiver=lambda m: notes.append(m) is None).run(None, max_calls=0)
    return summary, [m.text for m in notes if m.kind == "answer"]


class OwnerContentionTests(unittest.TestCase):
    def test_bad_turn_is_not_a_lost_event_even_when_full(self):
        for kind in ("same", "old", "raw_second", "raw_first"):
            with self.subTest(kind=kind):
                box = LiveInbox(capacity=1, reserve=0)
                owner = OwnerInput(box)
                if kind == "raw_first":
                    box.post("chat", "manual", 2, STATUS)
                else:
                    owner.post(2, "/停")
                with self.assertRaises(ValueError):
                    if kind == "raw_second":
                        box.post("chat", "manual", 3, STATUS, timeout=0)
                    else:
                        owner.post({"same": 2, "old": 1, "raw_first": 3}[kind], "/开", timeout=0)
                self.assertEqual(box.status()["rejected"], 0)
                summary, _ = finish(box)
                self.assertEqual(summary["received"], 1)
                self.assertTrue(box.status()["complete"])

    def test_valid_full_turn_still_counts_as_unserved(self):
        box = LiveInbox(capacity=1, reserve=0)
        owner = OwnerInput(box)
        owner.post(2, "/停")
        with self.assertRaises(TimeoutError):
            owner.post(3, "/开", timeout=0)
        self.assertEqual(box.status()["rejected"], 1)
        with self.assertRaises(RuntimeError):
            finish(box)

    def test_waiting_old_command_loses_to_new_question_even_if_queue_stays_full(self):
        box = LiveInbox(capacity=1, reserve=0)
        owner, waiting = OwnerInput(box), Event()
        owner.post(1, "/停")
        with observe_wait(box, waiting), ThreadPoolExecutor(1) as pool:
            old = pool.submit(OwnerInput(box).post, 2, "/开", timeout=4)
            try:
                self.assertTrue(waiting.wait(2))
                # Keep the real condition until the new writer has won the only vacancy.
                with box._lock:
                    self.assertEqual(box.pop_due(box.clock()).seq, 1)
                    owner.post(3, "/查", timeout=0)
                with self.assertRaises(ValueError):
                    old.result(timeout=2)
                self.assertEqual(box.status()["rejected"], 0)
                self.assertEqual(box.pop_due(box.clock()).seq, 3)
            finally:
                box.close()

    def test_one_winner_for_two_personal_channels(self):
        box, ready = LiveInbox(), Barrier(2, timeout=2)

        def compete(line):
            owner = OwnerInput(box)
            ready.wait()
            try:
                owner.post(1, line)
                return line
            except ValueError:
                return None

        with ThreadPoolExecutor(2) as pool:
            winners = [r for r in pool.map(compete, ("/停", "/查")) if r]
        self.assertEqual(len(winners), 1)
        OwnerInput(box).post(2, "/查")
        stats, answers = finish(box)
        self.assertEqual((stats["received"], stats["retried_personal"]), (2, 0))
        self.assertIn("已暂停" if winners[0] == "/停" else "没有暂停", answers[-1])

    def test_keyboard_pause_wins_on_both_sides_of_a_demo_restore(self):
        for first in ("demo", "keyboard"):
            with self.subTest(first=first):
                box = WorkshopInbox()
                if first == "demo":
                    box.post("control", "prefs", 1, RESUME)
                with patch("builtins.input", side_effect=["/停", "退出"]), redirect_stdout(StringIO()):
                    console_input(box)
                if first == "keyboard":
                    self.assertIsNone(box.post("control", "prefs", 1, RESUME))
                Source(box, "inbox").post("letter", 1, "@我 交接任务")
                OwnerInput(box).post(12, "/查")
                stats, answers = finish(box)
                self.assertEqual(stats["alerts"], 0)
                self.assertIn("已暂停", answers[0])

    def test_zero_timeout_does_not_queue_behind_sleeping_demo(self):
        box, waiting, started = WorkshopInbox(), Event(), Event()
        for seq in range(1, box.capacity + 1):
            box.post("chat", "filler", seq, STATUS, timeout=0)

        def pause_now():
            started.set()
            with self.assertRaises(TimeoutError):
                OwnerInput(box).post(1, "/停", timeout=0)

        with observe_wait(box, waiting), ThreadPoolExecutor(2) as pool:
            demo = pool.submit(box.post, "control", "prefs", 1, RESUME, timeout=6)
            try:
                self.assertTrue(waiting.wait(2))
                manual = pool.submit(pause_now)
                self.assertTrue(started.wait(2))
                manual.result(timeout=1)  # Watchdog. No vacancy or demo release yet.
                self.assertFalse(demo.done())
                # A fresh keyboard pause now wins the sole vacancy. The demo
                # must retire while the queue is still full, not take a later slot.
                with box._lock:
                    self.assertIsNotNone(box.pop_due(box.clock()))
                    with patch("builtins.input", side_effect=["/停", "退出"]), redirect_stdout(StringIO()):
                        console_input(box)
                self.assertIsNone(demo.result(timeout=2))
                pending = box.read_boundary()[1]
                self.assertEqual((len(pending), box.superseded), (box.capacity, 1))
                self.assertEqual((pending[-1].key, pending[-1].value), ("manual", "暂停所有提醒"))
                self.assertFalse(any(e.key == "prefs" for e in pending))
            finally:
                box.close()


if __name__ == "__main__":
    unittest.main()
