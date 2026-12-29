"""Synthetic live-mode ledgers only."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit
import inspect_failures as tool
from test_audit import TICKET, SYNC, STATE


class Inspection(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "private.db"
        self.file = self.path.with_suffix(".dat")
        self.file.write_bytes(b"example")
        self.db = audit.database(self.path,"engine","live")
        self.addCleanup(self.db.close)
        def begin(n):
            t = dict(TICKET, task="private", attempt=str(n))
            audit.operate(self.db,"begin",dict(ticket=t,sync=SYNC,state=STATE))
            return t
        def finish(t, result, content):
            return audit.operate(self.db,"finish",dict(ticket=t, result=result, seq=0,
                                 evidence_sha256=hashlib.sha256(content).hexdigest()))
        finish(begin(1),"failure",b"old")
        pending = begin(2)
        finish(begin(3),"success",b"done")
        self.receipt = finish(pending,"failure",b"example")
        finish(begin(4),"failure",b"other")
        begin(5)  # Later work remains in flight.

    def check(self, **kw):
        return tool.inspect(self.path, "engine", (2,1), **kw)

    def test_out_of_order_and_prior_anchor(self):
        before = self.path.read_bytes()
        unknown = self.check(evidence=[self.file])
        self.assertEqual(unknown["status"],"ambiguous")
        self.assertEqual([x["slot"] for x in unknown["first_candidates"]],[1,2])
        r = self.check(anchor=(1,1),evidence=[self.file])
        self.assertEqual(r,self.check(open_slot=2,evidence=[self.file]))
        self.assertEqual(r["status"],"unique")
        self.assertEqual(r["first_candidates"],[dict(slot=2,report=False,matched_files=[1],
                         receipt=audit.fingerprint(self.receipt),evidence=self.receipt["evidence"],
                         same_input=True,same_work=True,
                         same_evidence=False)])
        self.assertEqual(r["second"]["slot"],4)
        self.assertEqual(r["second"]["matched_files"],[])
        for item in ("private","example","other",str(self.path),self.receipt["signature"]):
            self.assertNotIn(item,json.dumps(r))
        self.assertEqual(self.path.read_bytes(),before)

    def test_reject_inconsistent_or_wrong_ledger(self):
        with self.assertRaises(ValueError): self.check(anchor=(1,0))
        with self.assertRaises(ValueError): self.check(open_slot=3)
        with self.assertRaises(ValueError): tool.inspect(self.path,"review",(2,1))
        with self.assertRaises(ValueError): tool.inspect(self.path,"engine",(2,0))
        with self.assertRaises(ValueError): tool.inspect(self.path,"engine",(3,1))
        with self.db:
            self.db.execute("UPDATE tickets SET receipt=(SELECT receipt FROM tickets WHERE rowid=2) WHERE rowid=4")
        with self.assertRaises(ValueError): self.check()

    def test_command_exit_and_evidence(self):
        def run(*args):
            argv = ["inspect_failures.py",str(self.path),"--role","engine","--before","2","1",*args]
            with patch.object(sys,"argv",argv), contextlib.redirect_stdout(io.StringIO()):
                return tool.main()
        self.assertEqual(run(),3)
        args = ("--anchor","1","1","--evidence",str(self.file))
        self.assertEqual(run(*args),4)
        other = self.file.with_suffix(".second")
        other.write_bytes(b"other")
        self.assertEqual(run(*args,"--evidence",str(other)),0)
