"""Force the wall clock to cross a rule update while processing older input."""
import time
import unittest
from concurrent.futures import wait
from unittest.mock import patch

from eventlab.domain import Event
from eventlab.model import Reply
from eventlab.runtime import Engine, realtime


class ClockEdgeTests(unittest.TestCase):
    def test_elapsed_time_is_not_quantized_to_windows_uptime_ticks(self):
        # Windows Python 3.10 can expose a 15.625 ms uptime clock.
        now = [0]
        def advance(_):
            now[0] += 2
        with patch.object(time, "sleep", advance), \
                patch.object(time, "monotonic_ns", lambda: 16_000_000 if now[0] else 0), \
                patch.object(time, "perf_counter_ns", lambda: now[0] * 1_000_000):
            event = Event(2, "organizer", "gate", 1, "北门")
            run = realtime([event], lambda _: self.fail("unexpected request"), method="rule_first")
        self.assertEqual(run["notifications"][0]["at"], 2)

    def run_stall(self, method, mute_at, *, delay=20):
        now = [0]
        events = [Event(0, "organizer", "gate", 1, "西门")]
        if method == "delta":
            events.append(Event(10, "inbox", "noise", 1, "进度已更新"))
        if mute_at is not None:
            events.append(Event(mute_at, "control", "rule", 1, "暂停所有提醒"))

        original = Engine.arrive
        reached = []

        def slow_arrival(engine, event):
            original(engine, event)
            if event.at == (10 if method == "delta" else 0):
                reached.append(event.at)
                now[0] = delay

        def complete(futures, **_):
            done, left = wait(futures, timeout=1)
            self.assertFalse(left)
            now[0] = max(now[0], 10)
            return done, left

        def sleep(seconds):
            now[0] += round(seconds * 1000)

        with patch.object(Engine, "arrive", slow_arrival), \
                patch.object(time, "perf_counter_ns", lambda: now[0] * 1_000_000), \
                patch.object(time, "sleep", sleep), patch("eventlab.runtime.wait", complete):
            run = realtime(events, lambda _: Reply('{"show":[1]}'), method=method)
        self.assertEqual(len(reached), 1, "did not exercise delayed input processing")
        return run

    def test_inline_cannot_backdate_a_notice_before_a_pause(self):
        self.assertEqual(self.run_stall("relay", 15)["notifications"], [])
        self.assertEqual(self.run_stall("relay", 20)["notifications"], [])

    def test_finished_work_rechecks_arrivals_up_to_its_publication_point(self):
        self.assertEqual(self.run_stall("delta", 15)["notifications"], [])
        self.assertEqual(self.run_stall("delta", 20)["notifications"], [])

    def test_future_mute_cannot_change_an_already_committed_delivery(self):
        for method in ("relay", "delta"):
            with self.subTest(method=method):
                row, = self.run_stall(method, 21)["notifications"]
                self.assertEqual(row["at"], 20)
