"""The second task can finish first. Neither a hash nor the clock identifies a repeated prompt."""
from copy import deepcopy
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from eventlab.domain import Event
from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.runtime import dispatch
from experiments.mixed import Mixed
from experiments.run_joint import recover
from experiments.run_reserve import capture, gate


def vote(job):
    return Reply(json.dumps({str(i+1): "是" for i in range(len(job.events))}), 1, (61, 8), "stop")


class ReserveTests(unittest.TestCase):
    def test_parallel_reversal_with_identical_prompts_needs_stable_tickets(self):
        events = [Event(0, "group", f"m-{i}", 1, "进度") for i in range(16)]
        started = threading.Barrier(2, timeout=3)
        release = threading.Event()

        def provider(job):
            started.wait()
            if job.events[0].key == "m-0":
                # The consumer can only dispatch the third job when the second call returned.
                if not release.wait(3):
                    raise TimeoutError("second task never completed")
                return vote(job)
            return Reply(json.dumps({str(i+1): "否" for i in range(8)}), 1, (72, 9), "stop")

        # A third queued background task cannot run while both slots are occupied.
        events += [Event(0, "group", f"m-{i}", 1, "第三批") for i in range(16, 24)]
        def third(job):
            if job.events[0].key == "m-16":
                release.set()
                return vote(job)
            return provider(job)

        row = capture(third, events, "会务", "local", "open", 3)
        self.assertIsNone(row["error"])
        self.assertEqual(row["peak_client"], 2)
        ordered = sorted(row["attempts"], key=lambda a: a["ticket"])
        self.assertEqual(ordered[0]["input_sha256"], ordered[1]["input_sha256"])
        self.assertEqual([x[2] for x in row["timeline"] if x[0] == "finish"][0], 1)
        run = recover(row, events, observer=Mixed("local", "会务", slots=2), admit=gate("open"))
        self.assertEqual(run["calls"][0]["usage"], (72, 9))
        self.assertEqual({n["key"] for n in run["notifications"]},
                         {f"group/m-{i}" for i in (*range(8), *range(16, 24))})
        wrong = deepcopy(row)
        next(x for x in wrong["timeline"] if x[0] == "finish")[2] = 0
        for trial, policy in ((wrong, "open"), (row, "chat")):
            with self.assertRaises(ValueError):
                recover(trial, events, observer=Mixed("local", "会务", slots=2), admit=gate(policy))
        ordered[1]["ticket"] = ordered[0]["ticket"]
        with self.assertRaises(ValueError):
            recover(row, events, observer=Mixed("local", "会务", slots=2), admit=gate("open"))

    def test_reservation_does_not_spin_or_block_a_later_interactive_arrival(self):
        for mode in ("chat", "urgent"):
            with self.subTest(mode=mode), ThreadPoolExecutor(1) as pool:
                inbox, engine = LiveInbox(), Mixed("priority", "文书", slots=2)
                occupied, admitted, release = threading.Event(), threading.Event(), threading.Event()
                calls = []
                def provider(job):
                    calls.append(job.kind)
                    if job.kind == "chat" or job.events[0].source == "organizer":
                        admitted.set()
                        return Reply("收到" if job.kind == "chat" else '{"show":[1]}', 1, (11, 4), "stop")
                    occupied.set()
                    if not release.wait(3):
                        raise TimeoutError("no front slot available")
                    return vote(job)
                count = []
                def decide(job, active):
                    count.append(job.kind)
                    return gate(mode)(job, active)
                for i in range(16):
                    inbox.post("group", f"post-{i}", 1, "公告")
                running = pool.submit(dispatch, inbox, provider, engine, max_calls=3, admit=decide)
                try:
                    self.assertTrue(occupied.wait(2))
                    if mode == "chat":
                        inbox.post("chat", "q", 1, "写一首诗")
                    else:
                        inbox.post("organizer", "gate", 1, "北门")
                    self.assertTrue(admitted.wait(2))
                    self.assertEqual(len(calls), 2)
                finally:
                    release.set()
                    inbox.close()
                run = running.result(timeout=3)
                self.assertEqual(len(run["calls"]), 3)
                self.assertLess(len(count), 10)
                self.assertEqual(engine.unstarted, 0)
                self.assertTrue(inbox.status()["complete"])
