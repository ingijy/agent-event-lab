"""Offline regression checks with synthetic references and isolated test ledgers."""
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit


VERSION = "a" * 40
SYNC = dict(role="engine", ready=VERSION, status="cached",
            options=dict(report="brief", priority="user_impact", reasoning="by_risk"))
TICKET = dict(role="engine", task="t", attempt="1", goal="g", candidate="v", criteria="c",
              input="i", work="w", variant="v", basis="b", risk="decision", purpose="work")
STATE = dict(next="build", pending=["a"], decision="d", evidence="e")
CALL = dict(id="1", scope="product", model=None, effort=None, input=8, output=2, arm="R")


class AuditTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.db"
        self.connect()

    def connect(self):
        self.db = audit.database(self.path, "engine", "replay")
        self.addCleanup(self.db.close)

    def begin(self, t=TICKET, sync=SYNC):
        return audit.operate(self.db, "begin", dict(ticket=t, sync=sync, state=STATE))

    def close_ticket(self, t=TICKET, report=None, **fields):
        payload = dict(ticket=t, result="success", evidence_sha256="c"*64, seq=0)
        return audit.operate(self.db, "finish", payload | fields, report)

    def test_idempotence_and_cancel(self):
        self.begin()
        self.assertEqual(self.begin()["status"], "already_pinned")
        receipt = self.close_ticket(result="cancelled", usage=[CALL, CALL])
        self.assertEqual(receipt, self.close_ticket(result="cancelled", usage=[CALL]))
        with self.assertRaises(ValueError):
            self.close_ticket(usage=[CALL])
        self.assertEqual(audit.operate(self.db, "restore", dict(ticket=TICKET))["status"], "closed")
        state = audit.operate(self.db, "summary", {})
        self.assertEqual((len(state["receipts"]), state["usage"]["product"]["tokens"]), (1, 10))

    def test_conflict_rolls_back_entire_attempt(self):
        self.begin()
        with self.assertRaises(ValueError):
            self.close_ticket(usage=[CALL, dict(CALL, input=9)])
        self.close_ticket(usage=[CALL])
        other = dict(TICKET, attempt="2")
        self.begin(other)
        with self.assertRaises((ValueError, sqlite3.IntegrityError)):
            self.close_ticket(other, usage=[dict(CALL, id="2"), CALL])
        state = audit.operate(self.db, "summary", {})
        self.assertEqual(state["open"], [["t", "2"]])
        self.assertEqual(state["usage"]["product"]["calls"], 1)

    def test_lane_and_pin(self):
        self.begin()
        for role, mode in [("review", "replay"), ("engine", "live")]:
            with self.assertRaises(ValueError):
                audit.database(self.path, role, mode)
        with self.assertRaises(ValueError):
            self.begin(dict(TICKET, role="review"))
        for bad in [dict(role="review"), dict(ready="b"*40), dict(status="review_required")]:
            with self.assertRaises(ValueError):
                self.begin(sync=SYNC | bad)
        with self.assertRaises(ValueError):
            self.close_ticket(dict(TICKET, candidate="v2"))

    def test_recovery_rechecks_authority(self):
        self.begin()
        point = dict(ticket=TICKET, state=dict(STATE, next="test"), seq=1)
        audit.operate(self.db, "save", point)
        self.db.close()
        self.connect()
        def restore(**control):
            return audit.operate(self.db, "restore", dict(ticket=TICKET, control=control))
        ctl = dict(pinned=VERSION, paused=False, authorized=True, budget_available=True,
                   inflight=True, seq=1, pending=["a"])
        self.assertEqual(restore(**ctl)["state"], point["state"])
        self.assertEqual(restore()["status"], "hold")
        for field, bad in dict(paused=True, authorized=False, budget_available=False, seq=0,
                               inflight=False, pinned="d"*40, pending=[]).items():
            with self.subTest(field=field):
                self.assertEqual(restore(**(ctl | {field: bad}))["status"], "hold")
        with self.assertRaises(ValueError):
            self.close_ticket(seq=0)

    def test_planned_repetition_and_retry(self):
        for purpose in ("replicate", "control", "independent"):
            self.assertIsNone(self.begin(dict(TICKET, attempt=purpose, purpose=purpose))["possible_overlap"])
        for i in range(1, 4):
            ticket = dict(TICKET, attempt=str(i))
            self.assertIsNone(self.begin(ticket)["possible_overlap"])
            result = self.close_ticket(ticket, result="failure")
            self.assertEqual("check_retry" in result["flags"], i == 3)
        for purpose in ("replicate", "control", "independent"):
            result = self.close_ticket(dict(TICKET, attempt=purpose, purpose=purpose), result="failure")
            self.assertNotIn("check_retry", result["flags"])
        changed = dict(TICKET, attempt="4", basis="fresh")
        self.begin(changed)
        self.assertNotIn("check_retry", self.close_ticket(changed, result="failure")["flags"])

    def test_overlap_and_reuse(self):
        self.begin()
        other = dict(TICKET, task="new")
        self.assertIsNotNone(self.begin(other)["possible_overlap"])
        self.close_ticket()
        self.assertIn("check_reuse", self.close_ticket(other)["flags"])

    def test_incomplete_usage(self):
        self.begin()
        unknown = dict(CALL, scope="development", input=None)
        receipt = self.close_ticket(usage=[CALL, unknown])
        dev = receipt["usage"]["development"]
        self.assertIsNone(dev["tokens"])
        self.assertIsNone(dev["known_tokens"])
        self.assertIsNone(dev["routing"][0]["effort"])
        self.assertEqual(receipt["usage"]["product"]["tokens"], 10)
        self.assertIsNone(receipt["report_match"])
        self.assertNotIn("review_decision_routing", receipt["flags"])
        other = dict(TICKET, task="next")
        self.begin(other)
        decision = self.close_ticket(other, usage=[dict(unknown, id="2", effort="low")])
        self.assertIn("review_decision_routing", decision["flags"])
        coverage = audit.operate(self.db, "summary", {})["usage_coverage"]
        self.assertEqual(coverage, dict(closed=2, development_with_records=2, product_with_records=1))

    def test_legacy_progress_does_not_prove_adoption(self):
        for role in ("engine", "review"):
            doc = dict(role=role, reported_at="2026-12-27T08:00:00Z",
                       event=dict(focus="integration", stage="verified", next="test", block="none"))
            result = audit.snapshot(role, doc)
            self.assertEqual(result["snapshot"], "reported")
            for field in ("rules", "recovery", "usage", "repeated_work"):
                self.assertIsNone(result[field])

    def test_observed_delivery(self):
        for style in ("brief", "evidence_first", "detailed"):
            t = dict(TICKET, task=style)
            self.begin(t, dict(SYNC, options=dict(SYNC["options"], report=style)))
            content = dict(conclusion="a", evidence="b", next="c", limits="d", conditions="e")
            report = audit.operate(self.db, "render", dict(ticket=t, content=content))
            with self.assertRaises(ValueError):
                self.close_ticket(t, dict(report, ticket=dict(report["ticket"], ready="b"*40)))
            if style == "brief":
                report["sections"].reverse()
            receipt = self.close_ticket(t, report)
            self.assertEqual(receipt["report_match"], style != "brief")
            self.assertEqual("report_mismatch" in receipt["flags"], style == "brief")


if __name__ == "__main__":
    unittest.main()
