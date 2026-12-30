"""Clock ties and integrity checks on deterministic, synthetic input."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.replay import check, digest, save, snapshot, verify
from eventlab.session import Session


QUERY = ("chat", "q", 1, "现在去哪个门？")
FIRST = ("organizer", "gate", 1, "西门")
CANCEL = ("organizer", "gate", 2, "取消")


class Steps(LiveInbox):
    """Deliver the next batch only after the last batch has been drained."""
    tick = 0

    def __init__(self, *batches):
        super().__init__()
        self.batches = list(batches)
        self.deliver()

    def deliver(self):
        for row in self.batches.pop(0):
            self.post(*row, timeout=0)
        if not self.batches:
            self.close()

    def clock(self):
        return self.tick

    def pause(self, active, deadline):
        if active:
            raise AssertionError("no model expected")
        if self.batches:
            self.deliver()
        elif deadline is not None:
            if deadline <= self.tick:
                raise AssertionError("timer made no progress")
            self.tick = deadline


def run(*batches):
    notes = []
    session = Session(Steps(*batches), receiver=lambda m: notes.append(m) is None, capture=True)
    totals = session.run(None, max_calls=0)
    if totals["visible"] != len(notes) or len(session.writes) != len(notes):
        raise AssertionError("missing writes")
    return session


class Exact(TestCase):
    def test_same_input_and_millisecond_can_have_two_valid_histories(self):
        staged = run([FIRST], [CANCEL])
        both = run([FIRST, CANCEL])
        self.assertEqual(staged.events, both.events)
        self.assertEqual([e["at"] for e in both.events], [0, 0])
        self.assertEqual([w["admitted"] for w in staged.writes], [1, 2])
        self.assertEqual(len(both.writes), 0)
        for session in (staged, both):
            events, info = snapshot(session)
            before = deepcopy(info)
            with patch("sys.stdout.write", side_effect=AssertionError("no second delivery")):
                self.assertEqual(verify(events, info), session.summary())
            self.assertEqual(info, before)

    def test_two_same_ms_equal_answers_have_distinct_prefixes(self):
        next_question = QUERY[:2] + (2, QUERY[-1])
        staged = run([QUERY], [next_question])
        together = run([QUERY, next_question])
        self.assertEqual(staged.events, together.events)
        for session, prefix in ((staged, [1, 2]), (together, [2, 2])):
            events, info = snapshot(session)
            answers = [r for r in info["terminal"] if r["kind"] == "answer"]
            self.assertEqual([a["admitted"] for a in answers], prefix)
            self.assertEqual(answers[0]["text"], answers[1]["text"])
            self.assertEqual(answers[0]["printed_ns"], answers[1]["printed_ns"])
            self.assertEqual(verify(events, info)["answers"], 2)
            info["terminal"][-1]["admitted"] -= 1
            with self.assertRaises(ValueError):
                verify(events, info)

    def test_written_time_cannot_cross_next_clock_even_when_both_copies_agree(self):
        events, info = snapshot(run([FIRST], [CANCEL]))
        next(row for row in info["schedule"] if row[0] == "written")[1] = 90_000_000
        info["terminal"][0]["printed_ns"] = 90_000_000
        with self.assertRaisesRegex(ValueError, "上一次写出"):
            verify(events, info)

    def test_rejects_one_changed_input_and_one_hidden_queue_edit(self):
        events, info = snapshot(run([FIRST], [CANCEL]))
        with self.assertRaisesRegex(ValueError, "输入"):
            verify([replace(events[0], value="北门"), events[1]], info)
        next(row for row in info["schedule"] if row[0] == "boundary")[2] = 2
        with self.assertRaises(ValueError):
            verify(events, info)

    def test_high_water_mark_and_other_consistency_failures(self):
        events, info = snapshot(run([FIRST], [QUERY], [CANCEL]))
        for field, value in (
                ("install", "other"), ("slots", True), ("window", 0), ("method", "hybrid"),
                ("terminal", info["terminal"][:-1]), ("schedule", info["schedule"][:-1]),
                ("schedule", info["schedule"] + [["live", False]]),
                ("schedule", [["live", 1]] + info["schedule"][1:]),
                ("summary", dict(info["summary"], visible=False))):
            with self.subTest(field=field), self.assertRaises((RuntimeError, ValueError)):
                verify(events, dict(info, **{field: value}))

    def test_only_captured_complete_zero_provider_sessions(self):
        for capture in (True, False):
            source = LiveInbox()
            source.post("chat", "u", 1, "普通任务")
            source.close()
            session = Session(source, capture=capture, receiver=lambda m: True)
            session.run(lambda job: Reply("行"), max_calls=1)
            with self.assertRaises(ValueError):
                snapshot(session)
        with self.assertRaises(ValueError):
            snapshot(Session(LiveInbox(), capture=True))

    def test_fresh_directory_external_digest_and_source_note(self):
        session = run([FIRST], [CANCEL])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "试验记录"
            key = save(session, path, detail={"synthetic": True})
            self.assertEqual(check(path, key), (session.summary(), key))
            with self.assertRaises(FileExistsError):
                save(session, path)
            with self.assertRaisesRegex(ValueError, "摘要"):
                check(path, digest(snapshot(run([FIRST, CANCEL]))[1]))
            (path / "context.json").write_text('{"synthetic": false}', encoding="utf8")
            with self.assertRaisesRegex(ValueError, "来源说明"):
                check(path, key)
            (path / "context.json").write_text('{"a":1,"a":1}', encoding="utf8")
            with self.assertRaisesRegex(ValueError, "JSON"):
                check(path, key)

    def test_absent_note_and_altered_output_do_not_pass(self):
        events, info = snapshot(run([FIRST], [CANCEL]), detail={"sample": "public"})
        with self.assertRaisesRegex(ValueError, "来源说明"):
            verify(events, info)
        info["terminal"][0]["text"] = "已签收"
        with self.assertRaisesRegex(ValueError, "终端"):
            verify(events, info, detail={"sample": "public"})
