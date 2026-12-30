"""Real input prefixes cannot be recovered from a rounded timestamp alone."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from eventlab.domain import Event
from experiments.analyze_live import analyze
from experiments.run_live import create, decode, encode, public_inputs, Trace
from experiments.run_joint import outputs, recover
from eventlab.cli import fingerprint


class LiveTraceTests(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "live-summary.json").is_file(),
        "Archive required: live-summary.json",
    )
    def test_reconstruct_both_public_captures_and_all_matched_replays(self):
        root = Path(__file__).resolve().parents[1] / "evidence"
        summary = json.loads((root / "live-summary.json").read_text(encoding="utf-8"))
        self.assertEqual(analyze(root / "live-8b.jsonl"), summary)

        # Preserve the failed preselected marker, even if earlier delivery explains it.
        trials = [t for x in summary["sizes"].values() for t in [x["capture"], *x["matched"]]]
        self.assertEqual(sum(sum(t["fact_evidence"]) for t in trials), 49)

    def test_no_missing_or_repeated_packet_when_reconstructing_the_online_stream(self):
        events = sorted(public_inputs(8), key=lambda e: e.at)
        stamps = encode(events, 8)
        self.assertEqual(decode(stamps, 8), events)
        for edited in (stamps[1:], stamps[:-1] + [stamps[0]], [[0, 1]] + stamps[1:2] + [[2, 0]] + stamps[3:]):
            with self.assertRaises(ValueError):
                decode(edited, 8)

    def test_two_operations_in_one_clock_tick_are_not_merged_after_the_fact(self):
        events = [Event(4, "inbox", "m", 1, "@我 核实材料"),
                  Event(5, "chat", "q", 1, "有新消息吗？"),
                  Event(5, "control", "pause", 1, "暂停所有提醒")]
        engine = Trace(create("B"))
        engine.arrive(events[0])
        engine.arrive(events[1])
        engine.flush(5)
        engine.commit_reads(engine.prepare_reads(5), 5, 5)
        engine.arrive(events[2])
        engine.flush(5)
        engine.flush(205)
        self.assertIn("@我 核实材料", engine.out["chats"][0]["answer"])
        row = dict(error=None, run=outputs(engine), attempts=[], stream_sha256=fingerprint(events),
                   timeline=engine.timeline)
        self.assertEqual(recover(row, events, observer=create("B")), row["run"])
        malformed = deepcopy(row)
        malformed["timeline"][0][2] = len(events)  # would apply the pause before the read
        with self.assertRaises(ValueError):
            recover(malformed, events, observer=create("B"))

    def test_delivery_cannot_skip_a_strictly_earlier_change_or_expiry(self):
        trials = (
            [Event(1, "chat", "q", 1, "有新消息吗？"),
             Event(2, "inbox", "m", 1, "@我 马上核对")],
            [Event(0, "control", "prefs", 1, "接下来1秒，暂停所有提醒"),
             Event(1, "chat", "q", 1, "有新消息吗？")],
            [Event(0, "probe", "case", 1, "28"),
             Event(1, "chat", "q", 1, "当前探头温度是多少？")],
        )
        for events in trials:
            with self.subTest(source=events[0].source):
                engine = Trace(create("B"))
                for e in events:
                    if e.at <= 1:
                        engine.arrive(e)
                engine.flush(1)
                # A forged client commits the prepared answer two seconds later.
                engine.commit_reads(engine.prepare_reads(1), 1, 2001)
                for e in events:
                    if e.at > 1:
                        engine.arrive(e)
                engine.arrive(Event(2001, "control", "end", 1, "暂停所有提醒"))
                engine.flush(2001)
                engine.flush(3000)
                stream = [*events, Event(2001, "control", "end", 1, "暂停所有提醒")]
                row = dict(error=None, run=outputs(engine), attempts=[], stream_sha256=fingerprint(stream),
                           timeline=engine.timeline)
                with self.assertRaises(ValueError):
                    recover(row, stream, observer=create("B"))
