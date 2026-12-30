"""Check cancellation separately from faults, privacy and restart semantics."""
import json
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

from eventlab.domain import Event
from eventlab.model import ClientStop, IncompleteStream, LocalModel, Reply, StreamError, read_stream
from eventlab.runtime import dispatch
from eventlab.ingress import LiveInbox
from experiments.analyze_yield import analyze, billing
from experiments.yielding import Controlled, INTERRUPTED, Yielding, schedule
from concurrent.futures import ThreadPoolExecutor


def frame(part="", stop=None):
    return b"data: " + json.dumps({"choices": [{"delta": {"content": part}, "finish_reason": stop}]}).encode()


def prime():
    e = Yielding("Y", "印务")
    for n in range(8):
        e.arrive(Event(n, "group", f"g{n}", 1, "印务有新通知"))
    return e, e.take(7)


class YieldTests(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "yield-8b.jsonl").is_file(),
        "Archive required: yield-8b.jsonl",
    )
    def test_every_observed_cost_gap_and_late_alert_is_visible_offline(self):
        path = Path(__file__).resolve().parents[1] / "evidence" / "yield-8b.jsonl"
        stats = analyze(path)
        self.assertEqual(stats["sha256"], "d1a98ac8dd7a0d8e02921b0d682be1bf308a1c47a7b71b32233431165667946c")
        self.assertEqual(stats["overall"]["flips"], 0)
        self.assertEqual([stats["overall"][a]["in_time"] for a in ("W", "Y")], [56, 20])
        self.assertEqual([stats["bills"][a]["total"] for a in ("W", "Y")], [10402, None])
        self.assertEqual(stats["interrupted"]["n"], stats["bills"]["Y"]["missing"])
        report = subprocess.check_output(
            [sys.executable, "-B", "-E", "-S", "-X", "utf8", "-m", "experiments.analyze_yield", str(path)],
            cwd=path.parents[1])
        self.assertIn(b"all 28 20 24 4 0", report)

    def test_partial_requests_never_earn_a_complete_total(self):
        bill = billing([{"usage": [20, 5], "finish_reason": "stop"},
                        {"usage": None, "finish_reason": INTERRUPTED}])
        self.assertIsNone(bill["total"])
        self.assertEqual((bill["known"], bill["calls"], bill["client_stops"]), (25, 2, 1))
        self.assertIsNone(billing([{"usage": [20, 5], "error": "TimeoutError"}])["total"])

    def test_schedule_has_all_pairs_and_the_second_half_is_reversed(self):
        cases = list(schedule())
        self.assertEqual(len(cases), 56)
        self.assertEqual([dict(c, repeat=1) for c in cases[:28]], cases[28:][::-1])

    def test_content_only_and_never_after_a_stop_or_billing_frame(self):
        def parse(lines):
            return read_stream(lines, 0, 2, clock=lambda: .04, interrupt=lambda: True)
        with self.assertRaises(ClientStop) as caught:
            parse([b": heartbeat", frame(), frame("  "), frame("是"), frame("no")])
        self.assertEqual(caught.exception.content_bytes, 5)
        self.assertFalse(hasattr(caught.exception, "text"))
        done = b"data: [DONE]"
        self.assertEqual(parse([frame("OK", "stop"), done]).text, "OK")
        usage = b'data: {"usage":{"prompt_tokens":10,"completion_tokens":1}}'
        # Billing still prevents a cooperative stop. It is not confirmation
        # that the provider finished generating the answer.
        with self.assertRaises(IncompleteStream) as incomplete:
            parse([usage, frame("OK"), done])
        self.assertEqual(incomplete.exception.usage, (10, 1))
        self.assertEqual(parse([usage, frame("OK"), frame("", "stop"), done]).usage, (10, 1))
        with self.assertRaises(StreamError) as bad:
            parse([b"data: {"])
        self.assertNotIsInstance(bad.exception, ClientStop)

    def test_transport_is_closed_after_deliberate_interruption(self):
        _, job = prime()
        with patch("eventlab.model.http.client.HTTPConnection") as http:
            con = http.return_value
            response = con.getresponse.return_value
            response.status = 200
            response.__iter__.return_value = iter([frame("a")])
            with self.assertRaises(ClientStop):
                LocalModel("offline")(job, interrupt=lambda: True)
            response.close.assert_called_once()
            con.close.assert_called_once()

    def test_cannot_reissue_an_obsolete_review_or_cancel_twice(self):
        for change in ("before", "during", "again"):
            e, job = prime()
            def edit():
                e.arrive(Event(9, "group", "g1", 2, "改由他人负责"))
            stop = Reply("", 1, None, INTERRUPTED)
            with self.assertRaises(ValueError):
                e.finish(job, 7, 8, stop)  # no user waiting
            e.arrive(Event(8, "chat", "q", 1, "说一句话"))
            if change == "before":
                edit()
                with self.assertRaises(ValueError):
                    e.finish(job, 7, 9, stop)
                continue
            e.finish(job, 7, 9, stop)
            self.assertEqual(e.take(9).kind, "chat")
            if change == "during":
                edit()
                with self.assertRaises(ValueError):
                    e.take(10)
            else:
                self.assertIs(e.take(10), job)
                e.arrive(Event(11, "chat", "q", 2, "再来一次"))
                with self.assertRaises(ValueError):
                    e.finish(job, 10, 12, stop)
            self.assertFalse(e.out["notifications"])

    def test_timeout_or_claimed_marker_cannot_trigger_hidden_retry(self):
        engine, job = prime()
        def broken(*args, **kwargs):
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            Controlled(engine, broken)(job)
        with self.assertRaises(ValueError):
            Controlled(engine, lambda *args, **kwargs: Reply("", 1, None, INTERRUPTED))(job)
        self.assertFalse(engine.out["interruptions"])

    def test_unknown_arrival_stops_once_and_identical_review_restarts_after_chat(self):
        engine, channel = Yielding("Y", "印务"), LiveInbox()
        started = threading.Event()
        jobs = []
        def model(job, *, interrupt):
            jobs.append(job)
            if len(jobs) == 1:
                started.set()
                if not engine.waiting.wait(3):
                    raise TimeoutError
                self.assertTrue(interrupt())
                raise ClientStop(1, 4)
            self.assertIsNone(interrupt)
            if job.kind == "chat":
                return Reply("49", 1, (10, 1), "stop")
            return Reply(json.dumps({str(i+1): "是" for i in range(8)}), 1, (102, 34), "stop")
        for i in range(8):
            channel.post("group", f"g{i}", 1, "清点人数")
        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(dispatch, channel, Controlled(engine, model), engine, max_calls=3)
            try:
                self.assertTrue(started.wait(3))
                channel.post("chat", "q", 1, "31+18")
            finally:
                channel.close()
            out = result.result(timeout=4)
        self.assertEqual(jobs[0], jobs[2])
        self.assertEqual([j.kind for j in jobs], ["event", "chat", "event"])
        self.assertEqual(out["chats"][0]["answer"], "49")
        self.assertEqual((out["interruptions"], out["invalid"], len(out["notifications"])), (1, 0, 8))
        self.assertIsNone(out["calls"][0]["usage"])
        self.assertEqual(engine.unstarted, 0)
