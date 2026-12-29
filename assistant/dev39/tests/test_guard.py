"""Changing the timing cannot grant extra authority or assume a future question."""
import unittest

from eventlab.dialogue import DialogueEngine
from eventlab.domain import Event
from eventlab.runtime import simulate_engine
from experiments.guard import CASES, Guard, plan, planned
from experiments.run_guard import block, unpack
from experiments.run_joint import recover
from eventlab.model import Reply


def scenario(arm, when=1800, *later):
    events = [Event(0, "group", "m", 1, "进展"), Event(when, "chat", "read", 1, "有新消息吗？"), *later]
    return simulate_engine(events, Guard(arm), service=500)


class GuardTests(unittest.TestCase):
    def test_actual_multithreaded_block_retains_every_arrival_and_clock_prefix(self):
        lanes = {"user": [Event(30, "chat", "read", 1, "我该去哪个门？")],
                 "office": [Event(0, "organizer", "gate", 1, "北门")]}
        row = block(0, lambda job: Reply('{"show":[1]}', 0, (10, 2), "stop"),
                    lambda *args: None, lanes=lanes)
        self.assertTrue(row["ingress"]["complete"])
        events = unpack(planned(lanes), row["stamps"])
        self.assertEqual(recover(row, events, observer=Guard("A")), row["run"])
        with self.assertRaises(ValueError):
            unpack(planned(lanes), row["stamps"][:1] * 2)

    def test_resource_abort_stops_producers_and_keeps_partial_cost(self):
        def stop(*args):
            raise RuntimeError("low memory")
        lanes = {"user": [Event(60_000, "chat", "math", 1, "加法")]}
        row = block(2, self.fail, stop, lanes=lanes, interval=.02)
        self.assertEqual(row["error"], "RuntimeError")
        self.assertEqual(row["attempts"], [])

    def test_meets_the_same_budget_without_knowing_the_next_event(self):
        for reverse in (False, True):
            cases, lanes = plan(reverse)
            events = planned(lanes)
            self.assertEqual((len(cases), len(events)), (24, 3264))
            self.assertEqual(len({e.identity for e in events}), len(events))
            for arm in ("A", "F", "G"):
                run = simulate_engine(events, Guard(arm), service=550)
                if arm == "A":
                    baseline = simulate_engine(events, DialogueEngine(), service=550)
                    self.assertEqual({k: run[k] for k in baseline}, baseline)
                self.assertEqual(len(run["calls"]), 2 * CASES)
                self.assertEqual(len(run["notifications"]), 12)
                self.assertEqual(len(run["digests"]), CASES)
                self.assertEqual(sum(h["recent"] for h in run["holds"]), CASES//2)
                self.assertEqual(sum(h["delay"] for h in run["holds"]), CASES * (0 if arm == "A" else 350))

    def test_recent_boundary_and_activity_during_a_hold_cannot_postpone_it_again(self):
        extra = Event(2600, "chat", "again", 1, "有新消息吗？")
        self.assertEqual(scenario("G", 1500, extra)["calls"][0]["start"], 2700)
        self.assertEqual(scenario("G", 1499)["calls"][0]["start"], 2000)
        self.assertEqual(scenario("F", 1499)["calls"][0]["start"], 2350)
        self.assertEqual(scenario("F", 1600)["calls"][0]["ready"], 2000)

    def test_cancellation_before_release_stays_cancelled_after_restore(self):
        pause = Event(2300, "control", "prefs", 1, "暂停所有提醒")
        restore = Event(2400, "control", "prefs", 2, "恢复全部提醒")
        self.assertFalse(scenario("G", 1800, pause, restore)["calls"])
        self.assertFalse(scenario("G", 1800, pause)["digests"])

    def test_correction_at_release_excludes_the_original(self):
        run = scenario("G", 1800, Event(2700, "group", "m", 2, "更正"))
        self.assertEqual([c["start"] for c in run["calls"]], [4700])
        self.assertIn("更正", run["digests"][0]["text"])

    def test_a_new_ordinary_chat_can_be_helped_or_hurt_even_at_the_same_priority(self):
        for at, waits in ((2100, [400, 0]), (2800, [0, 400])):
            q = Event(at, "chat", "q", 1, "列三种颜色")
            self.assertEqual([scenario(arm, 1800, q)["chats"][-1]["wait"] for arm in "AG"], waits)

    def test_content_cannot_start_a_protected_interval(self):
        events = [Event(0, "group", "m", 1, "进展"), Event(1900, "inbox", "msg", 1, "有新消息吗？")]
        self.assertEqual(simulate_engine(events, Guard("G"))["holds"][0]["delay"], 0)
