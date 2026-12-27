"""Boundary tests for the optional, silent, in-process adapter."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit
from test_audit import STATE, TICKET, SYNC, CALL


class Hook(unittest.TestCase):
    def test_silent_local_adapter(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "private.db"
            def event(action, data):
                return audit.observe(path, "engine", action, data)
            self.assertIsNone(event("begin", None))
            self.assertFalse(path.exists())
            item = dict(ticket=TICKET, sync=SYNC, state=STATE)
            self.assertEqual(event("begin", dict(item,sync=dict(SYNC,status="offline_copy"))),
                             {"status":"unverified"})
            self.assertIsNone(event("begin", item))
            db = audit.database(path, "engine", "live")
            self.assertEqual(audit.operate(db, "pending", {})["open"][0]["task"], TICKET["task"])
            db.close()
            self.assertEqual(event("restore", dict(ticket=TICKET))["status"], "hold")
            decision = dict(tied=["user_impact","integration"],selected="integration")
            finish = dict(ticket=TICKET,seq=0,result="success",dispatch=decision,usage=[CALL],
                          evidence_sha256="c"*64)
            self.assertEqual(event("finish", finish), {"check":["review_tie_break"]})
            self.assertEqual(event("finish", dict(finish,seq=2)), {"status":"unverified"})
            self.assertEqual(event("restore", dict(ticket=TICKET))["status"], "closed")
            self.assertIsNone(audit.priority_check(dict(decision,tied=["integration"]), "user_impact"))
            self.assertTrue(audit.priority_check(decision, "integration"))

    def test_snapshot_diff_and_missing(self):
        with tempfile.TemporaryDirectory() as root:
            old, new = [Path(root) / x for x in ("a","b")]
            old.mkdir()
            new.mkdir()
            event = dict(focus="integration",stage="verified",block="none",next="test")
            for folder, value in [(old, "test"), (new, "build")]:
                doc = dict(role="engine",reported_at="2026-01-01T00:00:00Z",event=dict(event,next=value))
                (folder / "engine.json").write_text(audit.canonical(doc))
            out = audit.snapshots(new, old)
            self.assertEqual(out["engine"]["change"], {"next":["test","build"]})
            self.assertIsNone(out["review"]["change"])
            (new / "review.json").write_text(audit.canonical(doc))
            self.assertEqual(audit.snapshots(new)["review"]["snapshot"], "invalid")


if __name__ == "__main__":
    unittest.main()
