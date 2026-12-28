"""Synthetic checks for the existing delivery path. No model or external API calls."""
import io
import json
import os
import sys
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit
import boundary as b
import progress as p
import test_observer as fx
from test_work import record
from test_audit import STATE,TICKET,SYNC

AT="2025-01-01T00:00:01Z"
PLAN=dict(at=AT,issue="integration",step="try",pick="raw_facts",why="transferable",
          vs=[["adapter_rules","deferred","answer_given"]],probe="new_source")
CHECK=dict(PLAN,at="2025-01-01T00:00:03Z",prior=AT,step="recheck",
           measure=["synthetic","missed",2,9],archive="4"*64)


class Decisions(unittest.TestCase):
    def setUp(self):
        self.f=fx.Observer()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.role("engine")

    def role(self,name):
        self.f.scope["roots"]={name:fx.A}
        self.name=name
        self.folder=self.f.root/name
        self.folder.mkdir(exist_ok=True)
        self.file=self.folder/"handoff.json"
        self.cfg=dict(role=name,scope=self.f.scope,decision_source=self.file.name)

    def sample(self):
        return b.report(self.folder,self.f.scan(),self.name,fx.READY,self.cfg,"unknown")

    def notes(self):
        return self.sample()[0]["work_record"].get("decisions")

    def test_original_ticket_report_must_match_closed_receipt(self):
        ledger=self.folder/"ledger.db"
        self.cfg["ledger"]=str(ledger)
        with closing(audit.database(ledger,"engine","live")) as db:
            event=dict(ticket=TICKET,sync=SYNC,state=STATE)
            audit.operate(db,"begin",event)
            report=audit.operate(db,"render",dict(event,content=dict.fromkeys(audit.LAYOUTS["brief"],fx.LEAK)))
            report["decisions"]=[PLAN,PLAN]
            record(self.file,report)
            self.assertIsNone(self.notes())
            job=dict(ticket=TICKET,result="success",seq=0,evidence_sha256="1"*64)
            audit.operate(db,"finish",job,report)
            self.assertEqual(self.notes()["origin"],"receipt")
            self.assertEqual(self.notes()["available"],1)
            self.assertNotIn("measure",self.notes()["recent"][0])
            self.assertNotIn(fx.LEAK,json.dumps(self.sample()[0]))
            record(self.file,dict(report,decisions=[CHECK]))
            self.assertIsNone(self.notes())

    def test_return_stage_readback_duplicates_and_privacy(self):
        self.role("review")
        record(self.file,dict(role=self.name,decisions=[CHECK,PLAN,PLAN],detail=fx.LEAK))
        data,kwargs=self.sample()
        notes=data["work_record"]["decisions"]
        self.assertEqual((notes["origin"],notes["available"]),("summary",2))
        a,z=notes["recent"]
        self.assertNotIn("measure",a)
        self.assertEqual((a["vs"],a["at"]),(PLAN["vs"],z["prior"]))
        self.assertEqual(z["measure"],CHECK["measure"])
        client=fx.Fake()
        record(self.f.root/"target.json",{})
        def send():
            with patch.object(p,"Client",return_value=client),redirect_stdout(io.StringIO()) as out:
                b.deliver(self.f.root,self.folder,"review",self.f.scan(),fx.READY,data,kwargs,"unknown")
            self.assertNotIn("decisions",out.getvalue())
            return audit.decode(out.getvalue())["status"]
        self.assertEqual((send(),send(),client.writes),("verified","cached",1))
        doc=client.get("review",p.BRANCH)[0]
        self.assertEqual(doc["data"],data)
        self.assertIsNone(client.get("engine",p.BRANCH)[0])
        for bad in (fx.LEAK,self.file.name,"decision_source"):
            self.assertNotIn(bad,json.dumps(doc))

    def test_optional_access_denied_or_unknown(self):
        self.assertIsNone(self.notes())
        record(self.file,dict(role="review",decisions=[PLAN]))
        self.assertIsNone(self.notes())
        record(self.file,dict(role="engine",decisions=[]))
        self.assertEqual(self.notes()["available"],0)
        with patch.object(b,"small",side_effect=AssertionError("unexpected access")):
            for n in ("../review/x.json","dir/doc.json","file:stream","*.json","local.json","NUL.json","broken",None):
                self.assertIsNone(b.existing_choices(self.folder,"engine",dict(self.cfg,decision_source=n),{}))
        record(self.file,dict(role="engine",decisions=[dict(PLAN,why=fx.LEAK)]))
        self.assertIsNone(self.notes())
        record(self.file,dict(role="engine",decisions=[PLAN,dict(PLAN,why=fx.LEAK)]))
        self.assertTrue(self.notes()["partial"])
        os.link(self.file,self.f.root/"link")
        self.assertIsNone(self.notes())

    def test_drop_unsupported_future_and_untrusted_data(self):
        for bad in (dict(why=fx.LEAK),dict(step="approved"),dict(at="2100-01-01T01:00:00Z"),
                    dict(at="2025-01-01T01:00:00"),dict(prior=AT),dict(archive=fx.LEAK),
                    dict(vs=[["raw_facts","deferred","slow"]]),dict(vs=[["control","deferred",fx.LEAK]]),
                    dict(measure=["synthetic","missed",10,9]),dict(measure=["synthetic","missed",True,9]),
                    dict(measure=["private","missed",1,2]),dict(extra=fx.LEAK)):
            self.assertEqual(p.decisions([dict(PLAN,**bad)],"engine"),[])
        self.assertEqual(p.decisions([dict(CHECK,measure=["self_use","tokens",1500,50])],"engine")[0]["measure"][2],1500)
        self.assertEqual(p.decisions([PLAN]*33,"engine"),[])
        self.assertIsNone(
            p.work_record({}, "engine",None,None,None,dict(role="review",origin="summary",rows=[PLAN])).get("decisions"))

    def test_bounded_history_keeps_stage_and_counts(self):
        rows=[dict(PLAN,at="2025-01-01T00:01:%02dZ"%i) for i in range(12)]
        view=self.f.scan()
        base=p.compact(view,"engine",fx.READY)
        def emit():
            return p.compact(view,"engine",fx.READY,choices=dict(role="engine",origin="summary",rows=rows))
        notes=emit()["work_record"]["decisions"]
        self.assertEqual((notes["available"],len(notes["recent"])),(12,8))
        self.assertTrue(notes["recent"][0]["at"].endswith("04.000+00:00"))
        cap=len(json.dumps(dict(data=base,sent_at="2000-01-01T00:00:00+00:00"),ensure_ascii=False,indent=2).encode())+1
        with patch.object(p,"MAX_BYTES",cap):
            self.assertEqual(emit(),base)


if __name__=="__main__":
    unittest.main()
