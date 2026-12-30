"""Negative controls for the offline retry comparison."""
from dataclasses import replace
import json
from pathlib import Path
import unittest

from experiments.analyze_reconnect import analyze, read_one, score
from experiments.make_reconnect import build, render
from experiments.outbox import accept, restore
from experiments.reconnect import Head, Page, Retry, retry_one
from experiments.reconnect_views import inspect, valid, visible
from experiments.run_reconnect import (
    ALLOW, BOOT, CONTROL_EDITS, MAIL, MAIL_EDITS, SESSION, START, TIMES, UNDO, arrivals, initial,
    prepare, run, source, stores,
)


def trial(mode="generation"):
    return Retry(SESSION, BOOT, mode, initial(mode), START)


def terminal(lane, mode="generation"):
    return Page(SESSION, BOOT, lane, START[lane], end=initial(mode)[lane])


class CursorTests(unittest.TestCase):
    def test_incomplete_at_deadline_is_unknown_and_cannot_reopen(self):
        t = trial()
        t.observe(20, terminal("mail"))
        t.observe(40, Page(SESSION, BOOT, "control", START["control"], following="more"))
        self.assertIsNone(t.decide(299))
        self.assertEqual(t.decide(300), ("timeout", ()))
        with self.assertRaises(ValueError):
            t.observe(300, replace(terminal("control"), cursor="more"))

    def test_equal_time_inputs_precede_decision(self):
        t = trial()
        t.observe(300, terminal("mail"))
        t.observe(300, terminal("control"))
        self.assertEqual(t.decide(300), ("review", ()))
        with self.assertRaises(ValueError):
            t.decide(300)

    def test_fail_closed_on_stale_scope_bad_identity_or_corrupt_stamp(self):
        p = terminal("mail")
        for bad in (dict(stream=2), dict(round_id="old"), dict(cursor="different"),
                    dict(lane="control"), dict(end=None), dict(following="extra"),
                    dict(end=Head(1, MAIL, None)), dict(end=Head(2, MAIL, 0)),
                    dict(end=Head(1, MAIL, 2)), dict(end=Head(1, UNDO, 1)), dict(end=Head(2, UNDO, 1)),
                    dict(end=Head(3, "撤回来信 b", 2)), dict(end=Head(2, ALLOW, 2)),
                    dict(changes=((2, MAIL),))):
            t = trial()
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                t.observe(5, replace(p, **bad))
            with self.assertRaises(ValueError):
                t.decide(300)

    def test_missing_or_forked_log_never_counts_as_complete(self):
        for p in (Page(SESSION, BOOT, "mail", START["mail"], end=Head(3, MAIL)),
                  Page(SESSION, BOOT, "mail", START["mail"], end=Head(3, MAIL), changes=((3, MAIL),)),
                  Page(SESSION, BOOT, "mail", START["mail"], end=Head(2, MAIL), changes=((2, UNDO),))):
            with self.assertRaises(ValueError):
                trial("log").observe(10, p)
        for delta in ({"cursor": "alpha"}, {"following": "alpha"}, {"following": "next"}):
            t = trial()
            t.observe(20, Page(SESSION, BOOT, "mail", START["mail"], following="next"))
            p = Page(SESSION, BOOT, "mail", "next", following="other")
            with self.assertRaises(ValueError):
                t.observe(40, replace(p, **delta))

    def test_forged_or_backward_times(self):
        for at in (9, True, 301, -1):
            t = trial()
            t.observe(10, terminal("mail"))
            with self.assertRaises(ValueError):
                t.observe(at, terminal("control"))
            with self.assertRaises(ValueError):
                t.decide(300)

    def test_hidden_revocation_is_indistinguishable_in_both_final_content_and_offset(self):
        for lane, edits, names in (("mail", MAIL_EDITS, ("return", "unmark")),
                                   ("control", CONTROL_EDITS, ("renew",))):
            def view(history, generations):
                return source(lane, edits[history], False, history=False, generations=generations)
            for history in names:
                self.assertEqual(view("repeat", False), view(history, False))
                self.assertNotEqual(view("repeat", True), view(history, True))


class ReceiptTests(unittest.TestCase):
    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "reconnect.jsonl").is_file(),
        "Archive required: reconnect.jsonl",
    )
    def test_offline_exercise_uses_real_pairs_and_calls_out_the_extra_one(self):
        data = build()
        self.assertEqual([p["changed"] for p in data["pairs"]], [False, False, True])
        self.assertEqual([p["good"]["line"] for p in data["pairs"]], [3, 37, 39])
        self.assertEqual([p["bad"]["line"] for p in data["pairs"]], [294, 109, 327])
        self.assertEqual(data["totals"]["snapshot"]["stale_additions"], 192)
        page = render()
        self.assertIn(data["digest"], page)
        self.assertIn("default-src 'none'", page)
        self.assertNotIn("__RECONNECT_DATA__", page)
        for text in ("fetch(", "localStorage", "XMLHttpRequest", "<script src", "navigator.sendBeacon"):
            self.assertNotIn(text, page)

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "reconnect.jsonl").is_file(),
        "Archive required: reconnect.jsonl",
    )
    def test_forbidden_twins_show_only_received_packets(self):
        path = Path(__file__).resolve().parents[1] / "evidence" / "reconnect.jsonl"
        rows = [json.loads(b) for b in path.read_bytes().splitlines()]
        result = inspect(path)
        self.assertEqual(result["snapshot"]["counts"]["fast"], {"distinct": 12, "shared": 36})
        self.assertEqual(result["log"]["counts"]["slow"], {"shared": 42, "extra": 6})
        self.assertEqual(result["generation"]["counts"]["slow"], {"shared": 48})
        for mode in result:
            # Check the signature against the pages emitted at the actual policy boundary.
            for row in rows:
                edits = MAIL_EDITS[row["mail"]], CONTROL_EDITS[row["control"]]
                wire = arrivals(trial(mode), edits, row["order"], row["empty"], TIMES[row["timing"]])
                self.assertEqual(visible(mode, row), tuple((t, p) for t, (p,) in wire))
            for pair in result[mode]["witnesses"]:
                need = rows[pair["needed"]-1]
                self.assertTrue(valid(need) and not need["prior"])
                if not pair["forbidden"] and not pair["alternative"]:
                    continue
                index, split = pair["alternative"] or (pair["forbidden"], None)
                bad = rows[index-1]
                self.assertFalse(valid(bad) or bad["prior"])
                self.assertEqual(visible(mode, need), visible(mode, bad, split))

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "reconnect.jsonl").is_file(),
        "Archive required: reconnect.jsonl",
    )
    def test_archived_trials_are_complete_and_match_receipts(self):
        base = Path(__file__).resolve().parents[1] / "evidence"
        with (base / "reconnect.jsonl").open("rb") as rows:
            report = analyze(rows)
        self.assertEqual(report, json.loads((base / "reconnect-summary.json").read_bytes()))
        self.assertEqual(report["all"]["wait300"]["stale_transmissions"], 84)
        self.assertEqual(report["all"]["generation"]["missed"], 48)
        self.assertEqual(report["all"]["generation"], report["all"]["log"])
        with (base / "reconnect.jsonl").open("rb") as rows:
            first = next(rows)
        with self.assertRaisesRegex(ValueError, "duplicate trial"):
            analyze([first, first])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            analyze([first])

    def test_two_invisible_states_and_separately_counted_transmissions(self):
        signatures = []
        for prior in (0, 1):
            with stores() as db:
                signatures.append(prepare(*db, prior))
                def arm(name, control, timing="middle"):
                    return run(db, name, (MAIL_EDITS["repeat"], CONTROL_EDITS[control]),
                               "MMCC", False, TIMES[timing])
                self.assertEqual(arm("snapshot", "repeat"), arm("snapshot", "renew"))
                self.assertEqual(arm("snapshot", "renew")["attempts"], 1)
                self.assertEqual(arm("snapshot", "renew")["effects"], 1)
                self.assertEqual(arm("position", "repeat")["attempts"], 0)
                for name in ("generation", "log"):
                    self.assertEqual(arm(name, "repeat")["attempts"], 1)
                    self.assertEqual(arm(name, "renew")["attempts"], 0)
                    self.assertEqual(arm(name, "renew")["effects"], prior)
                    self.assertEqual(arm(name, "repeat", "slow")["result"], "timeout")
        self.assertEqual(len(set(signatures)), 1)

    def test_bounded_wait_cannot_see_the_last_page(self):
        with stores() as db:
            prepare(*db, 0)
            for mode in ("now", "wait100", "wait300", "generation", "log"):
                at_risk = run(db, mode, (MAIL_EDITS["withdraw"], ()), "CCMM", False, TIMES["slow"])
                self.assertEqual(at_risk["attempts"], int(mode in ("now", "wait100", "wait300")))

    def test_change_after_source_cut_has_no_visibility_at_dispatch(self):
        # Even a complete snapshot cannot cover a subsequent change awaiting the next round.
        for mode in ("log", "generation"):
            with stores() as (s, r):
                prepare(s, r, 0)
                t = trial(mode)
                pending = []
                def with_later_change():
                    for at, batch in arrivals(t, ((), ()), "MMCC", False, TIMES["fast"]):
                        if at == 60:  # Mail finished at 40, control is still syncing.
                            pending.append(UNDO)
                        yield at, batch
                result = retry_one(s, r, "mail", t, with_later_change(), lambda _: None)
                self.assertEqual(result, "inserted")
                accept(s, SESSION, "next", pending.pop())
                self.assertFalse(restore(s, SESSION)[1]["mail"].eligible)
                self.assertEqual(r.execute("SELECT COUNT(*) FROM effects").fetchone()[0], 1)

    def test_oracle_rejects_dropped_or_tampered_observations(self):
        with self.assertRaisesRegex(ValueError, "incomplete"):
            analyze([])
        with self.assertRaisesRegex(ValueError, "duplicate json"):
            json.loads('{"trial":1,"trial":1}', object_pairs_hook=read_one)
        key = ("return", "renew", "MMCC", False, "middle", 1)
        record = dict(at=220, result="repeated", effects=1, attempts=1, state="acknowledged")
        self.assertEqual(score(key, "snapshot", record)["stale_transmissions"], 1)
        for change in ({"attempts": 0}, {"attempts": True}, {"at": 219}, {"effects": 2}):
            with self.assertRaisesRegex(ValueError, "receipt"):
                score(key, "snapshot", {**record, **change})
