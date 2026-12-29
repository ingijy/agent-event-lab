"""Foreground input, synthetic controls and witnessed one-answer boundaries."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from threading import Event as Signal
import unittest
from unittest.mock import patch

from eventlab.cli import fingerprint
from eventlab.domain import Event
from eventlab.live import Console, WorkshopInbox, console_input, play
from eventlab.model import fake
from eventlab.runtime import ReplayInput, dispatch
from experiments.run_joint import outputs, recover
from experiments.run_live import Trace, create


class WorkshopInputTests(unittest.TestCase):
    def test_user_actually_overlaps_busy_producer(self):
        answer = Signal()
        def image():
            if not answer.wait(1):
                raise AssertionError("the keyboard waited for the image")
            return Event(0, "screen", "gate", 1, "南门")
        class Receiver(Console):
            def log(self, at, kind, text):
                super().log(at, kind, text)
                if kind == "answer" and "定位" in text:
                    answer.set()
        def ask(channel):
            channel.post("chat", "typed", 1, "请问，我现在在哪个门？")
        with redirect_stdout(StringIO()):
            result = play({}, image, lambda job: fake(job, 1), Receiver(), during=ask)
        self.assertEqual(result["ingress"]["consumed"], 2)
        self.assertTrue(result["ingress"]["complete"])
        self.assertEqual(len(result["chats"]), 1)
        self.assertEqual(result["notifications"][0]["text"], "集合地点为南门")

    def test_exit_after_speaking_drains_other_lanes_and_keeps_explicit_preference(self):
        streams = {"sample": [Event(80, "control", "prefs", 1, "恢复全部提醒")],
                   "mail": [Event(105, "inbox", "fresh", 1, "@我 下班前确认")]}
        with redirect_stdout(StringIO()), patch("builtins.input", side_effect=["先别给我发任何提醒了", "退出"]):
            run = play(streams, None, self.fail, Console(), max_calls=0, during=console_input)
        self.assertEqual(run["superseded_demo_controls"], 1)
        self.assertEqual(run["ingress"]["consumed"], 2)
        self.assertEqual(run["notifications"], [])

    def test_manual_resume_and_no_phantom_recovery(self):
        box = WorkshopInbox()
        box.post("control", "manual", 1, "先别给我发任何提醒了")
        box.post("inbox", "quiet", 1, "@我 旧件")
        box.post("control", "prefs", 2, "恢复全部提醒")
        box.post("inbox", "quiet2", 1, "@我 仍需静音")
        box.post("control", "manual", 2, "把所有提醒都打开")
        box.post("inbox", "fresh", 1, "@我 新件")
        box.close()
        with redirect_stdout(StringIO()):
            run = box.run(lambda job: fake(job, 1), Console(window=2))
        self.assertEqual(box.superseded, 1)
        self.assertEqual([n["key"] for n in run["notifications"]], ["fresh"])
        self.assertEqual(run["ingress"]["accepted"], 5)

    def test_no_wait_for_idle_preference_expiry(self):
        engine = Console()
        with redirect_stdout(StringIO()):
            engine.arrive(Event(0,"control","manual",1,"接下来999秒，暂停所有提醒"))
        self.assertIsNone(engine.timer())
        self.assertEqual(engine.state.expiry, 999000)
        self.assertEqual(engine.state.allowed, set())

    def test_custom_files_do_not_gain_a_keyboard_sender(self):
        box = WorkshopInbox()
        with redirect_stdout(StringIO()), patch("builtins.input", side_effect=[
                "来信 @我 请签收", "公告 南门", "群聊 暂停所有提醒", "温度如何？", "退出"]):
            console_input(box, demo=False)
        self.assertEqual(box.status()["accepted"], 1)
        self.assertEqual(box.pop_due(box.clock()).source, "chat")


def record(events):
    source = ReplayInput(events)
    source.clock = lambda: 0
    source.pause = lambda *_: None
    trace = Trace(create("B"))
    dispatch(source, None, trace, max_calls=0)
    return dict(run=outputs(trace), attempts=[], timeline=trace.timeline, error=None,
                stream_sha256=fingerprint(events))


class IndependentWriteTests(unittest.TestCase):
    def test_two_answers_in_same_millisecond_and_no_unreported_writes(self):
        events = [Event(0, "chat", "q", 1, "温度是多少？"), Event(0, "chat", "q", 2, "有新消息吗？")]
        row = record(events)
        self.assertEqual([op[0] for op in row["timeline"]].count("read_one"), 2)
        self.assertEqual(row["run"], recover(row,events,observer=create("B")))
        for edit in ("missing", "wrong", "future"):
            changed = deepcopy(row)
            i = next(i for i,t in enumerate(changed["timeline"]) if t[0]=="read_one")
            if edit=="missing":
                del changed["timeline"][i]
            if edit=="wrong":
                changed["run"]["chats"][0]["answer"]="未知答案"
            if edit=="future":
                changed["timeline"][i][-1]+=1
            with self.assertRaises(ValueError):
                recover(changed,events,observer=create("B"))

    def test_queued_irrelevant_data_rechecked_independently(self):
        events = [Event(0,"chat","q",1,"我该去哪个门？"),
                  *(Event(0,"inbox","routine",i,"例行通知") for i in range(1,19))]
        row = record(events)
        read, = [t for t in row["timeline"] if t[0]=="read_one"]
        self.assertLess(read[-2], read[-1])
        self.assertEqual(row["run"], recover(row,events,observer=create("B")))
        stale = events[:-1]+[Event(0,"organizer","gate",1,"西门")]
        row["stream_sha256"] = fingerprint(stale)
        with self.assertRaises(ValueError):
            recover(row,stale,observer=create("B"))


if __name__ == "__main__":
    unittest.main()
