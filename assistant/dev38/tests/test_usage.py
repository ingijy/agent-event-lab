"""Negative protocol controls. A closed SSE connection isn't a valid decision."""
import json
import time
import unittest

from eventlab.feeds import board
from eventlab.model import read_stream, selected
from eventlab.runtime import Engine
from eventlab.scoring import measure, savings


def frames(reason="stop", usage=None, done=True):
    if usage is None:
        usage = {"prompt_tokens": 11, "completion_tokens": 5, "total_tokens": 16}
    choice = {"delta": {"content": '{"show":[1]}'}, "finish_reason": reason}
    yield b"data: " + json.dumps({"choices": [choice]}).encode()
    yield b"data: " + json.dumps({"choices": [], "usage": usage}).encode()
    if done:
        yield b"data: [DONE]"


class UsageTests(unittest.TestCase):
    def test_truncated_but_parseable_decision_is_costly_and_cannot_publish(self):
        engine = Engine()
        engine.arrive(board())
        job = engine.take(0)
        engine.finish(job, 0, 90, read_stream(frames("length"), time.monotonic(), 2))
        m = measure(dict(engine.out, mode="realtime"))
        self.assertEqual(m["total_tokens"], 16)
        self.assertEqual(engine.out["notifications"], [])
        self.assertEqual(m["invalid"], 1)
        self.assertIsNone(savings(m, m))

    def test_inconsistent_total_is_not_a_measured_cost(self):
        bad = dict(prompt_tokens=11, completion_tokens=5, total_tokens=17)
        self.assertIsNone(read_stream(frames(usage=bad), time.monotonic(), 2).usage)

    def test_usage_survives_missing_done_marker_as_diagnostic_only(self):
        with self.assertRaises(RuntimeError) as exc:
            read_stream(frames(done=False), time.monotonic(), 2)
        self.assertEqual(getattr(exc.exception, "usage", None), (11, 5))

    def test_disconnect_after_usage_keeps_only_consistent_counts(self):
        def broken(conflict):
            yield from frames(done=False)
            if conflict:
                yield b'data: {"usage":{"prompt_tokens":11,"completion_tokens":6}}'
            raise ConnectionResetError()
        for conflict in (False, True):
            with self.assertRaises((ConnectionResetError, RuntimeError)) as exc:
                read_stream(broken(conflict), time.monotonic(), 2)
            self.assertEqual(getattr(exc.exception, "usage", None), None if conflict else (11, 5))

    def test_two_conflicting_show_fields_must_not_select_the_last(self):
        with self.assertRaises(ValueError):
            selected('{"show":[],"show":[1]}', ("a",))

    def test_normal_stop_remains_usable(self):
        reply = read_stream(frames(), time.monotonic(), 2)
        self.assertEqual(reply.usage, (11, 5))
        self.assertEqual(selected(reply.text, ("a",)), ["a"])
