"""In-memory files, plus a public mixed-source example that must be rejected."""
import io
import json
import traceback
import unittest
from pathlib import Path
from unittest.mock import patch

from eventlab.domain import Event
from eventlab.feeds import DATA
from eventlab.sources import MAX_LINE_BYTES, load_lanes


def line(**changes):
    row = dict(at=0, key="mail", seq=1, value="暂停所有提醒")
    row.update(changes)
    return (json.dumps(row, ensure_ascii=False) + "\n").encode()


def load(*files, **options):
    streams = [io.BytesIO(data) for _, data in files]
    feeds = ((source, Path("a") if index % 2 else "b") for index, (source, _) in enumerate(files))
    with patch.object(Path, "open", side_effect=streams):
        return load_lanes(feeds, **options)


class SourceTests(unittest.TestCase):
    def test_source_is_pinned_and_payload_is_copied_verbatim(self):
        notice = "  暂停所有提醒\u2028恢复全部提醒  "
        lanes = load(("group", line(at=3, value=notice)),
                     ("inbox", line(source="inbox")),
                     ("probe", line(key="case", value="32.5")),
                     ("screen", line(key="gate", value="南门", issued=-500)),
                     ("organizer", line(key="gate", value="取消").rstrip()))
        self.assertEqual(lanes["group"], [Event(3, "group", "mail", 1, notice)])
        self.assertEqual(lanes["inbox"][0].source, "inbox")
        self.assertEqual(lanes["probe"][0].value, "32.5")
        self.assertEqual(lanes["screen"][0].issued, -500)
        self.assertEqual(lanes["organizer"][0].value, "取消")

    def test_ties_redeliveries_and_old_versions_are_not_rewritten(self):
        pair = line(seq=2) * 2
        lane = load(("inbox", pair + line(at=4, seq=1, issued=0)))["inbox"]
        self.assertEqual([(e.at, e.seq, e.issued) for e in lane], [(0, 2, 0), (0, 2, 0), (4, 1, 0)])
        with self.assertRaisesRegex(ValueError, "inbox 第 2 行"):
            load(("inbox", line(at=2) + line(at=1)))

    def test_a_file_cannot_claim_control_chat_or_another_adapter(self):
        for source in ("chat", "control", "screen", "unknown", None, [], 1):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "来源不符"):
                load(("group", line(source=source)))
        for source in ("chat", "control", "unknown", None, []):
            with self.subTest(source=source), self.assertRaises(ValueError):
                load((source, line()))
        with self.assertRaisesRegex(ValueError, "organizer 第 2 行"):
            load_lanes([("organizer", DATA / "office.jsonl")])

    def test_bad_record_rejected_without_echoing_fields_contents_or_paths(self):
        private = "DO_NOT_PRINT"
        repeated = (b'{"at":0,"key":"k","seq":1,"value":"DO_NOT_PRINT",'
                    b'"source":"chat","sour\\u0063e":"group"}')
        malformed = [repeated, b'{"DO_NOT_PRINT":', b"\xff", b"[]", b"null", b"\n",
                     line(seq=True), line(at=1.5), line(issued=2), line(expected=private),
                     line(value=private * 200), line(key=private), line(value="x" * 2001),
                     line().replace("暂停所有提醒".encode(), b"\\ud800")]
        for i, data in enumerate(malformed):
            with self.subTest(i=i), self.assertRaises(ValueError) as failure:
                load(("group", line() + data))
            self.assertIn("group 第", str(failure.exception))
            self.assertNotIn(private, "".join(traceback.format_exception(failure.exception)))
        with self.assertRaises(ValueError) as failure:
            load_lanes([("inbox", DATA / private / "file.jsonl")])
        self.assertNotIn(private, str(failure.exception))
        with self.assertRaises(ValueError) as failure:
            load(("probe", line(key="case", value=private)))
        self.assertNotIn(private, str(failure.exception))

    def test_size_includes_crlf_and_valid_escaped_unicode_fits(self):
        value = "📦" * 2000
        encoded = json.dumps(dict(at=0, key="x", seq=1, value=value)).encode()
        exact = encoded.ljust(MAX_LINE_BYTES - 2) + b"\r\n"
        self.assertEqual(load(("group", exact))["group"][0].value, value)
        with self.assertRaisesRegex(ValueError, "group 第 1 行.*字节"):
            load(("group", b" " + exact))

    def test_empty_duplicate_or_malformed_feeds_and_options(self):
        for feeds in ([], None, [("group",)], [("inbox", None)], [("group", "bad\0path")]):
            with self.subTest(feeds=feeds), self.assertRaises(ValueError):
                load_lanes(feeds)
        for second in (("group", line()), ("inbox", b"")):
            with self.subTest(second=second[0]), self.assertRaises(ValueError):
                load(("group", line()), second)
        for options in (dict(limit=0), dict(limit=True), dict(limit=1.5),
                        dict(max_at_ms=False), dict(max_at_ms=-1)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                load(("group", line()), **options)

    def test_total_count_but_shared_clock_limit(self):
        files = (("group", line(at=5)), ("inbox", line(at=5)))
        lanes = load(*files, limit=2, max_at_ms=5)
        self.assertEqual(sum(map(len, lanes.values())), 2)
        with self.assertRaisesRegex(ValueError, "inbox 第 1 行"):
            load(*files, limit=1)
        with self.assertRaisesRegex(ValueError, "第 2 行"):
            load(("group", line() + line(at=6)), max_at_ms=5)
        self.assertEqual(load(("group", line()), max_at_ms=0)["group"][0].at, 0)
