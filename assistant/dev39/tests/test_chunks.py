import json
from pathlib import Path
import unittest

from eventlab.model import Job, StreamError, read_stream
from eventlab.triage import Review
from experiments.analyze_chunks import boundary, observe, prefix
from experiments.factors import chunks
from experiments.record import Meter
from experiments.run_mixed import prepare

ROOT = Path(__file__).resolve().parents[1]


def data(text, *, finish=None):
    entry = dict(choices=[dict(delta=dict(content=text), finish_reason=finish)])
    return b"data: " + json.dumps(entry).encode()


class TestChunks(unittest.TestCase):
    def test_first_member_alone_cannot_authorize_a_delivery(self):
        provisional = '{"1":"是",'
        self.assertEqual(prefix(provisional, 2), ["是"])
        seen = []
        with self.assertRaises(StreamError):
            read_stream([data(provisional)], 0, 1, clock=lambda: .01, on_content=seen.append)
        self.assertEqual(seen, [provisional])
        reply = read_stream([data(provisional), data('"1":"否","2":"否"}', finish="stop"), b"data: [DONE]"],
                            0, 1, clock=lambda: .01, on_content=seen.append)
        with self.assertRaises(ValueError):
            Review("event", 0, (), (None, None), protocol="vote").select(reply.text)

    def test_requires_delimiters_and_consecutive_indices(self):
        self.assertEqual(prefix('{"1":"是"', 2), [])
        self.assertEqual(prefix('{"2":"是","1":"否"}', 2), [])
        self.assertEqual(prefix('{"1":"是","2":"否"', 2), ["是"])
        self.assertEqual(prefix('{"1":"是","2":"否"}', 2), ["是", "否"])
        self.assertEqual(prefix('{"1":"是","2":"否"}', 3), ["是"])
        self.assertEqual(prefix('{"1":"是的","2":"是"}', 2), [])

    def test_meter_retains_fragment_and_actual_cost_on_bad_stream(self):
        def incomplete(job, *, on_content):
            return read_stream([data("partial"), b'data: {"usage":{"prompt_tokens":9,"completion_tokens":4}}'],
                               0, 1, clock=lambda: .05, on_content=on_content)

        meter = Meter(incomplete, chunks=True)
        with self.assertRaises(StreamError):
            meter(Job("chat", 0, ()))
        self.assertEqual(meter.calls[0]["chunks"][0][1], "partial")
        self.assertEqual(meter.calls[0]["usage"], (9, 4))
        self.assertNotIn("text", meter.calls[0])
        self.assertEqual(meter.active, 0)

    def test_time_and_text_integrity(self):
        a = dict(text='{"1":"是","2":"否"}', start_ms=0, end_ms=7, first_ms=1,
                 chunks=[(1, '{"1'), (3, '":"是",'), (6, '"2":"否"}')])
        self.assertEqual(observe(a, 2), ({1: (3, "是"), 2: (6, "否")}, 6))
        for bad in (dict(first_ms=2), dict(end_ms=5), dict(text='{"1":"否","2":"否"}'),
                    dict(chunks=[(1, '{"1'), (0, '":"是",'), (6, '"2":"否"}')])):
            with self.assertRaises(ValueError):
                observe(a | bad, 2)
        self.assertEqual(boundary(1501.4, (1, 2), 1500), "timely")
        self.assertEqual(boundary(1502.4, (1, 2), 1500), "uncertain")
        self.assertEqual(boundary(1503.4, (1, 2), 1500), "late")

    def test_order_reverses_and_corpus_is_unchanged(self):
        trials = list(chunks(prepare("example", ROOT)))
        self.assertEqual([t[-1] for t in trials], [(a, i) for i, order in enumerate(("BDDB", "DBBD")) for a in order])
        for trial in trials:
            self.assertEqual(trial[4], trials[0][4])
