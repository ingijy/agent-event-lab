"""Approved aggregate -> original stage -> reread. No live service or work data."""
from contextlib import closing,redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit
import boundary as b
import progress as p
import replay_pair as replay
import test_observer as fx
from test_work import record
from test_audit import TICKET,STATE,SYNC
from test_replay_pair import sample
from test_decisions import PLAN
from test_outputs import sample as dataset


NOTE=dict(cause="ordering",symptom="missed",basis="replay",action="fix")


def trial(meter=True,miss=False,slots=1):
    rows=sample(slots)
    if miss:
        rows[-1]["receipts"].pop(0)
    for arm in rows[2:]:
        if meter:
            arm["meter"]={k:sum(c[k] for c in arm["calls"]) for k in ("input","output")}
            arm["meter"]["calls"]=len(arm["calls"])
    return replay.owner_effect(replay.compare(*rows),source="synthetic",model="a")


class Findings(unittest.TestCase):
    def setUp(self):
        self.f=fx.Observer()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.side("engine")

    def side(self,role):
        self.role=role
        self.f.scope["roots"]={role:fx.A}
        self.folder=self.f.root/role
        self.folder.mkdir(exist_ok=True)
        self.file=self.folder/"current.json"
        self.cfg=dict(role=role,scope=self.f.scope,decision_source=self.file.name,share_outcomes=True)

    def read(self):
        return b.report(self.folder,self.f.scan(),self.role,fx.READY,self.cfg,"unknown",stage=True)

    def close(self,key,note=None):
        path=self.folder/"lane.db"
        self.cfg.update(ledger=str(path))
        with closing(audit.database(path,"engine","live")) as db:
            ticket=dict(TICKET,attempt=key)
            audit.operate(db,"begin",dict(ticket=ticket,sync=SYNC,state=STATE))
            event=dict(ticket=ticket,result="failure",seq=0,evidence_sha256="4"*64)
            if note is not None:
                event["diagnosis"]=note
            r=audit.operate(db,"finish",event)
            self.assertEqual(r,audit.operate(db,"finish",event))
            with self.assertRaises(ValueError):
                audit.operate(db,"finish",dict(event,diagnosis=dict(NOTE,cause="policy")))
            return r

    def test_no_report_and_two_different_causes_for_identical_evidence(self):
        first=self.close("one")
        second=self.close("two",NOTE)
        note=dict(receipt=audit.fingerprint(first),evidence=first["evidence"],diagnosis=dict(NOTE,cause="policy"))
        record(self.file,dict(role=self.role,failures=[note],details=fx.LEAK))
        data,_=self.read()
        a,z=data["work_record"]["failures"]
        self.assertEqual((a["slot"],a["cause"],a["origin"],a["report"]),(1,"policy","linked_summary",False))
        self.assertEqual((z["slot"],z["cause"],z["origin"],z["same_prior"]),(2,"ordering","receipt",1))
        for key in (note["receipt"],note["evidence"],second["signature"],fx.LEAK,"current.json"):
            self.assertNotIn(key,json.dumps(data))
        for bad in ([dict(note,evidence="1"*64)],[dict(note,receipt="0"*64)],
                    [note,dict(note,diagnosis=NOTE)],[dict(note,diagnosis=dict(NOTE,cause=fx.LEAK))]):
            record(self.file,dict(role=self.role,failures=bad))
            item=self.read()[0]
            self.assertEqual(item["work_record"]["failures"][0]["cause"],"unknown")
            self.assertEqual(item["management"]["evidence_links"]["failures"],"partial")
            self.assertNotIn(fx.LEAK,json.dumps(item))

    def test_invalid_detail_does_not_block_old_closure(self):
        self.close("one",dict(NOTE,extra=fx.LEAK))
        self.cfg.pop("decision_source")
        data=self.read()[0]
        self.assertEqual(data["work_record"]["failures"][0]["cause"],"unknown")
        self.assertEqual(data["management"]["evidence_links"]["decisions"],"not_configured")
        self.assertNotIn(fx.LEAK,json.dumps(data))

    def test_actual_comparison_retains_cost_and_regression_in_separate_cells(self):
        for slots in (1,2):
            row=dict(PLAN,**trial(miss=True,slots=slots))
            pair=p.decisions([row],"review")[0]["effect"]
            metrics={k:(x,y) for k,x,y in pair["metrics"]}
            self.assertEqual(metrics["tokens"],(30,20))
            self.assertEqual(metrics["critical_missed"],(0,1))
            self.assertEqual(metrics["critical_correct_on_time"],(1,0))
            self.assertNotIn("critical_p95_ms",metrics)
            self.assertEqual(pair["concurrency"],slots)
        self.assertNotIn("tokens",dict((v[0],v[1:]) for v in trial(False)["effect"]["metrics"]))
        self.assertIn(["critical_p95_ms",3,3],trial()["effect"]["metrics"])

    def test_unbound_wrong_denominator_and_unapproved_text(self):
        item=dict(PLAN,**trial())
        for change in ({"concurrency":True},{"cases":-1},{"metered":False},{"model":fx.LEAK}):
            self.assertFalse(p.decisions([dict(item,effect=dict(item["effect"],**change))],"engine"))
        self.assertFalse(p.decisions([dict(PLAN,effect=item["effect"])],"engine"))
        for key in ("critical_correct_on_time","chat_correct_on_time"):
            row=deepcopy(item)
            next(m for m in row["effect"]["metrics"] if m[0]==key)[1]=0
            self.assertFalse(p.decisions([row],"engine"))
        bad=dict(PLAN,**trial(miss=True))
        bad["effect"]["metrics"].append(["critical_p95_ms",1,0])
        self.assertFalse(p.decisions([bad],"engine"))
        for k in ("due","critical_due","missed","received"):
            row=deepcopy(item)
            next(m for m in row["effect"]["metrics"] if m[0]==k)[1]+=1
            self.assertFalse(p.decisions([row],"engine"))

    def test_one_approved_source_and_original_transmission(self):
        self.side("review")
        row=dict(PLAN,**trial(),situation="new_source",integration="reproduced")
        agg=dict(dataset(),kind="dataset",at="2025-01-01T01:00:04Z",covered_from=fx.T0,
                 covered_to="2025-01-01T01:00:04Z",open_at_start=0,arrivals=0)
        record(self.file,dict(role=self.role,results=[agg,agg],decisions=[row],detail=fx.LEAK))
        self.cfg["share_outcomes"]=False
        self.assertIsNone(self.read()[0]["work_record"]["results"])
        self.cfg["share_outcomes"]=True
        d,kwargs=self.read()
        w=d["work_record"]
        self.assertEqual(len(w["results"]),1)
        self.assertEqual(w["results"][0]["valid_added"],2)
        self.assertEqual(w["decisions"]["recent"][0]["effect"]["cases"],3)
        self.assertEqual(d["management"]["evidence_links"]["results"],"available")
        client=fx.Fake()
        record(self.f.root/"target.json",{})
        with patch.object(p,"Client",return_value=client),redirect_stdout(io.StringIO()):
            for _ in range(2):
                b.deliver(self.f.root,self.folder,self.role,self.f.scan(),fx.READY,d,kwargs,"unknown")
        self.assertEqual(client.writes,1)
        self.assertEqual(client.get(self.role,p.BRANCH)[0]["data"],d)
        self.assertNotIn(fx.LEAK,json.dumps(d))
        self.assertNotIn("stream_sha256",json.dumps(w))
        record(self.file,dict(role="engine",decisions=[row],results=[agg]))
        d=self.read()[0]
        self.assertIsNone(d["work_record"]["results"])
        self.assertNotIn("decisions",d["work_record"])

    def test_pressure_prefers_evidence_over_format_and_activity(self):
        rows=[dict(PLAN,**trial(),at="2025-01-01T01:00:0%dZ"%i) for i in range(1,6)]
        record(self.file,dict(role=self.role,decisions=rows))
        full=self.read()[0]
        wrapper=dict(data=full,sent_at="2025-01-01T02:00:00+00:00")
        size=len(audit.canonical(wrapper).encode())
        with patch.object(p,"MAX_BYTES",size+1):
            self.assertEqual(self.read()[0],full)
            self.assertEqual(audit.decode(p.wire(wrapper)),wrapper)
        with patch.object(p,"MAX_BYTES",size-1):
            small=self.read()[0]
            self.assertEqual(small["work_record"]["decisions"],full["work_record"]["decisions"])
            self.assertLess(len(small["work_record"]["timeline"]["recent"]),
                            len(full["work_record"]["timeline"]["recent"]))

    def test_unmatched_ticket_holds_all_extensions(self):
        r=self.close("one")
        fake=dict(ticket=r["ticket"],decisions=[PLAN],results=[dict(role="engine",at=PLAN["at"],kind="integration",cases=1)])
        record(self.file,fake)
        d=self.read()[0]
        self.assertEqual(d["management"]["evidence_links"]["decisions"],"unmatched")
        self.assertNotIn("decisions",d["work_record"])
        self.assertIsNone(d["work_record"]["results"])
