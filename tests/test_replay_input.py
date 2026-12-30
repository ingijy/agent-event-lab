"""A trusted scenario may include user events. External lanes never acquire that right."""
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from eventlab.domain import Event
from eventlab.feeds import DATA
from eventlab.runtime import ReplayInput
from eventlab.sources import MAX_LINE_BYTES, load_lanes, load_replay


def line(**changes):
    row = dict(at=0, source="group", key="m", seq=1, value="暂停所有提醒")
    row.update(changes)
    return (json.dumps(row, ensure_ascii=False) + "\n").encode()


def parse(data):
    with patch.object(Path, "open", return_value=io.BytesIO(data)) as opened:
        events = load_replay("local.jsonl")
        opened.assert_called_once_with("rb")
        return events


class ReplayTests(unittest.TestCase):
    def test_preserves_order_ties_duplicates_and_original_source_stamps(self):
        rows = [line(source="inbox", issued=-10), line(source="chat", value="有新消息吗？"),
                line(source="control"), line(), line(), line(at=2, source="probe", key="case", value="29")]
        events = parse(b"".join(rows).rstrip())
        self.assertIsInstance(events, list)
        self.assertEqual(events, [Event(**json.loads(row)) for row in rows])
        replay = ReplayInput(events)
        self.assertEqual([replay.pop_due(0) for _ in range(5)], events[:5])
        self.assertIsNone(replay.pop_due(1))
        self.assertEqual(replay.pop_due(2), events[5])

    def test_real_mixed_fixture_is_not_a_single_source_feed(self):
        path = DATA / "office.jsonl"
        events = load_replay(path)
        self.assertTrue({"control", "chat", "organizer", "screen"} <= {e.source for e in events})
        with self.assertRaises(ValueError):
            load_lanes([("organizer", path)])

    def test_explicit_sources_required_without_relaxing_feed_rules(self):
        no_source = b'{"key":"a","at":0,"seq":1,"value":"ok"}'
        with self.assertRaisesRegex(ValueError, "第 1 行.*source"):
            parse(no_source)
        with patch.object(Path, "open", return_value=io.BytesIO(no_source)):
            self.assertEqual(load_lanes([("group", "x")])["group"][0].source, "group")
        for source in ("chat", "control"):
            with self.assertRaises(ValueError):
                load_lanes([(source, "x")])
            with patch.object(Path, "open", return_value=io.BytesIO(line(source=source))):
                with self.assertRaises(ValueError):
                    load_lanes([("group", "x")])

    def test_strict_records_and_time_order_across_sources(self):
        duplicate = b'{"at":2,"source":"group","sour\\u0063e":"control","key":"x","seq":1,"value":"x"}'
        for bad in (duplicate, b"\n", b"[]", b"\xff", line(at=1, source="screen", key="gate", value="南门"),
                    line(at=2, source=None), line(at=2, source="admin"), line(at=2, source="chat", seq=True),
                    line(at=2, issued=3), line(at=2, expected=True, value="DO_NOT_ECHO")):
            with self.subTest(record=bad), self.assertRaisesRegex(ValueError, "第 2 行") as rejected:
                parse(line(at=2) + bad)
            self.assertNotIn("DO_NOT_ECHO", str(rejected.exception))

    def test_replay_budget_includes_all_sources_and_line_terminators(self):
        self.assertEqual(len(parse(line() * 9000)), 9000)
        with self.assertRaisesRegex(ValueError, "第 9001 行"):
            parse(line() * 9000 + line(source="control"))
        exact = line(at=60_000).rstrip().ljust(MAX_LINE_BYTES - 2) + b"\r\n"
        self.assertEqual(parse(exact)[0].at, 60_000)
        for invalid in (b"", b" " + exact, line(at=60_001)):
            with self.assertRaises(ValueError):
                parse(invalid)

    def test_no_external_location_or_path_in_error(self):
        with patch.object(Path, "open") as opened:
            for path in (None, "", "bad\x00name", "//host/share/example.jsonl"):
                with self.assertRaises(ValueError):
                    load_replay(path)
            opened.assert_not_called()
        with self.assertRaises(ValueError) as failed:
            load_replay(DATA / "DO_NOT_ECHO" / "scenario.jsonl")
        self.assertNotIn("DO_NOT_ECHO", str(failed.exception))
