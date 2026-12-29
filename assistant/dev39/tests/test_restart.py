from io import StringIO
import json
import sqlite3
import unittest

from eventlab.attention import ALLOW
from experiments.outbox import accept, deliver, initialize, receive, restore
from experiments.analyze_restart import measure
from experiments.run_restart import CHANGES, MAIL, branches, snapshot, path_for, write_exit


class RestartTests(unittest.TestCase):
    def test_completed_trial_serializes_with_a_separate_identifier(self):
        f = StringIO()
        write_exit(f, 5, "once", "acknowledged", 96, {}, [], {})
        self.assertEqual(json.loads(f.getvalue())["trial"], 5)

    def setUp(self):
        self.s, self.r = sqlite3.connect(":memory:"), sqlite3.connect(":memory:")
        for conn in (self.s, self.r):
            self.addCleanup(conn.close)
        initialize(self.s, self.r)
        accept(self.s, 1, "g", ALLOW)
        accept(self.s, 1, "mail", MAIL)

    def test_input_and_receipt_conflicts_fail_closed(self):
        self.assertFalse(accept(self.s, 1, "mail", MAIL))
        with self.assertRaises(ValueError):
            accept(self.s, 1, "mail", "撤回来信 a")
        self.assertEqual(snapshot(self.s, self.r, 1)["versions"], 1)
        self.assertEqual(receive(self.r, 1, "mail", "甲", unique=True), "inserted")
        self.assertEqual(receive(self.r, 1, "mail", "甲", unique=True), "repeated")
        with self.assertRaises(ValueError):
            receive(self.r, 1, "mail", "乙", unique=True)
        self.assertEqual(receive(self.r, 2, "mail", "甲", unique=True), "inserted")

    def test_fail_on_projection_drift_and_unrelated_paths(self):
        with self.s:
            self.s.execute("UPDATE outgoing SET ref=4")
        with self.assertRaises(ValueError):
            restore(self.s, 1)
        with self.assertRaises(ValueError):
            deliver(self.s, self.r, 1, "mail", "guarded")
        for path in ("", "../outside", ".", "a/b", "bad:name"):
            with self.assertRaises(ValueError):
                path_for(path)

    def test_replaying_then_allowing_again_cannot_reanimate_an_old_notification(self):
        before, outcomes = branches(self.s, self.r, 1, "guarded")
        self.assertEqual(before["effects"], 0)
        self.assertEqual(len(outcomes), len(CHANGES))
        for row in outcomes:
            valid = row["change"] in ("same", "stable")
            self.assertEqual(row["after"]["effects"], int(valid))
            self.assertEqual(row["after"]["eligible"], valid)
            self.assertEqual(row["after"]["read"], row["change"] == "read")
            self.assertEqual(row["after"]["handled"], row["change"] == "handled")
            self.assertEqual(row["attempts"], ["inserted", "confirmed"] if valid else ["withheld"]*2)

    def test_local_unconfirmed_has_two_measurably_different_recipient_states(self):
        def stop_at(cut):
            def call(where):
                if where == cut:
                    raise RuntimeError("stop")
            return call

        with self.assertRaises(RuntimeError):
            deliver(self.s, self.r, 1, "mail", "guarded", stop_at("receipt_open"))
        left = snapshot(self.s, self.r, 1)
        with self.assertRaises(RuntimeError):
            deliver(self.s, self.r, 1, "mail", "guarded", stop_at("received"))
        right = snapshot(self.s, self.r, 1)
        self.assertEqual(left["sender_hash"], right["sender_hash"])
        self.assertEqual([left["effects"], right["effects"]], [0, 1])
        self.assertEqual(deliver(self.s, self.r, 1, "mail", "guarded"), "repeated")
        self.assertEqual(snapshot(self.s, self.r, 1)["effects"], 1)

    def test_hidden_withdrawal_at_restart_can_still_create_a_stale_effect(self):
        # Both sources contain a withdrawal, but only the first has caught up before retry.
        for stream, catch_up_first in ((2, True), (3, False)):
            accept(self.s, stream, "grant", ALLOW)
            accept(self.s, stream, "mail", MAIL)
            if catch_up_first:
                accept(self.s, stream, "undo", "撤回来信 a")
            deliver(self.s, self.r, stream, "mail", "guarded")
            if not catch_up_first:
                accept(self.s, stream, "undo", "撤回来信 a")
            state = snapshot(self.s, self.r, stream)
            self.assertFalse(state["eligible"])
            self.assertEqual(state["effects"], 0 if catch_up_first else 1)

    def test_rejected_or_unacknowledged_attempt_is_not_proof_of_delivery(self):
        before, outcomes = branches(self.s, self.r, 1, "guarded")
        example = next(row for row in outcomes if row["change"] == "withdraw")
        measure(before, example)
        example["after"]["effects"] = 1
        with self.assertRaisesRegex(ValueError, "receipt"):
            measure(before, example)
