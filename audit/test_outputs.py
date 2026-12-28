"""Offline, synthetic-only checks for role work records."""
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit
import boundary as b
import native
import progress as p
import test_observer as fx
import test_work as wf
from test_audit import STATE,TICKET,SYNC


def change(tid,key,name,op="add",status="completed"):
    changes=[dict(path=fx.LEAK+"/"+name,kind=dict(type=op),diff=fx.LEAK)]
    return fx.line("event_msg",8,type="item_completed",thread_id=tid,
                   item=dict(type="FileChange",id=key,status=status,changes=changes))


def sample():
    return dict(role="review",at="2025-01-01T01:00:05Z",started=fx.T0,source="public_events",topic="duplicate",
                cases=12,unique=11,valid=9,valid_added=2,labeled=10,held_out=2)


def mapping(row):
    return dict(base="local",path=["aggregate.json"],kind="dataset",fields={k:["stats",k] for k in row})


class Outputs(unittest.TestCase):
    def setUp(self):
        self.fx=fx.Observer()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.folder=self.fx.root/"review"
        self.folder.mkdir()
        self.profile=dict(role="review",scope=dict(self.fx.scope,roots=dict(review=fx.A)))

    def source(self,row):
        wf.record(self.folder/"aggregate.json",dict(stats=dict(row,private=fx.LEAK)))
        self.profile["work_sources"]=[mapping(row)]

    def read(self):
        return b.existing_results(self.folder,"review",self.profile)

    def test_incremental_actor_event_dedup_and_redaction(self):
        f=self.fx
        f.scan()
        with f.a.open("ab") as a:
            a.write(change(fx.A,"one","scenarios.json")*2+change(fx.A,"two","score.py","delete")+
                    change(fx.A,"bad","test.py",status="failed")+change(fx.C,"foreign","secret.md"))
        with f.b.open("ab") as a:
            a.write(change(fx.B,"three","test_cases.py","update"))
        native.mark(f.db,fx.A,"before","file_change",native.ms(fx.T0),1)
        f.db.commit()
        first=f.scan()
        record=p.compact(first,"engine",fx.READY)["work_record"]
        lead=record["activity"]["lead"]
        self.assertEqual((lead["incomplete"],lead["unclassified"]),(1,1))
        self.assertEqual(set(lead["hints"]),{"dataset","scoring"})
        self.assertEqual(lead["hints"]["dataset"]["add"],1)
        self.assertEqual(lead["hints"]["scoring"]["delete"],1)
        self.assertEqual(record["activity"]["children"]["hints"]["tests"]["update"],1)
        self.assertIsNone(record["results"])
        self.assertEqual(f.scan(),first)
        self.assertEqual(f.stats["bytes"],0)
        for text in (fx.LEAK,"test_cases.py","scenarios.json","score.py"):
            self.assertNotIn(text,json.dumps(first))
            self.assertNotIn(text,"\n".join(f.db.iterdump()))

    def test_unknown_and_mixed_are_one_event(self):
        self.assertEqual(native.edit_hint([dict(path=r"folder\dataset.csv",kind="add"),
                                           dict(path="test.py",kind="delete")]),"mixed:mixed")
        for bad in (None,[],[None],[{}]*129,dict(path="abc"),[dict(path=42,kind={})]):
            self.assertEqual(native.edit_hint(bad),"unknown:unknown")

    def test_closed_outcomes_only_and_no_ticket_text(self):
        path=self.fx.root/"ledger.db"
        ticket=dict(TICKET,purpose="independent",work="private")
        audit.observe(path,"engine","begin",dict(ticket=ticket,sync=SYNC,state=STATE))
        self.assertEqual(p.read_tickets(path,"engine")["outcomes"],{})
        audit.observe(path,"engine","finish",dict(ticket=ticket,seq=0,result="blocked",evidence_sha256="b"*64))
        old=path.read_bytes()
        data=p.compact(self.fx.scan(),"engine",fx.READY,ledger=p.read_tickets(path,"engine"))
        self.assertEqual(data["work_record"]["outcomes"],dict(independent=dict(blocked=1)))
        self.assertNotIn("private",json.dumps(data))
        self.assertEqual(path.read_bytes(),old)

    def test_matched_receipts_are_side_specific_and_verdict_free(self):
        w=wf.Work()
        self.addCleanup(w.doCleanups)
        w.setUp()
        def read(role):
            return b.own_receipt(role,w.facts(role))
        self.assertEqual(read("engine"),"submitted")
        self.assertIsNone(read("review"))
        sig=wf.write(w.claim,w.entry)
        self.assertEqual(read("review"),"picked_up")
        for decision in ("needs_revision","other"):
            wf.write(w.reply,w.meta+f"[领取]({w.claim.name})摘要 `{sig}`。本轮判定 **{decision}**")
            self.assertEqual(read("review"),"returned")
            self.assertEqual(read("engine"),"submitted")
        wf.write(w.claim,"changed")
        self.assertIsNone(read("review"))
        self.assertIsNone(read("engine"))
        with self.assertRaises(ValueError):
            p.compact(self.fx.scan(),"engine",fx.READY,receipt="returned")

    def test_totals_not_additions_and_snapshots_not_intervals(self):
        self.assertIsNone(self.read())
        base=dict(kind="dataset",role="review",cases=12,at=sample()["at"])
        row=p.output_summary(base,"review")
        for key in ("valid_added","passed","arrivals"):
            self.assertNotIn(key,row)
        self.assertEqual(row["source"],"unknown")
        full=dict(sample(),covered_from=fx.T0,covered_to=base["at"],arrivals=0,open_at_start=0)
        for arrivals in (0,1):
            self.source(dict(full,arrivals=arrivals))
            self.assertEqual(p.output_summary(self.read()[0],"review")["arrivals"],arrivals)
        for changes in (dict(covered_to=fx.T0),dict(arrivals=False),dict(open_at_start=-1),
                        dict(covered_from="2025-01-01T01:00:01Z")):
            self.source(dict(full,**changes))
            self.assertEqual(self.read(),[])
        self.source(dict(sample(),arrivals=0))
        self.assertEqual(self.read(),[])

    def test_invalid_sources_do_not_interrupt_or_extend_scope(self):
        for changes in (dict(source=fx.LEAK),dict(topic=fx.LEAK),dict(role="engine"),dict(valid_added=10),dict(unique=7),
                        dict(cases=True),dict(started=None),dict(at="2100-01-01T01:00:00Z"),
                        dict(at="2025-01-01T01:00:00"),dict(passed=9,failed=4),dict(secret=1)):
            self.source(dict(sample(),**changes))
            self.assertEqual(self.read(),[])
        self.source(sample())
        src=self.profile["work_sources"][0]
        with patch.object(b,"small",side_effect=AssertionError("unexpected access")):
            for parts in (["..","file.json"],["engine","file.json"],["/file.json"],["a\\b.json"],
                          ["file.json:alt"],["*.json"],["q"]*7):
                self.profile["work_sources"]=[dict(src,path=parts)]
                self.assertEqual(self.read(),[])
            self.profile["work_sources"]=[src]*4
            self.assertEqual(self.read(),[])
        self.profile["work_sources"]=[src]
        path=self.folder/"aggregate.json"
        path.write_bytes(b"{}"*40000)
        self.assertEqual(self.read(),[])
        path.write_bytes(b'{"a":1,"a":2}')
        self.assertEqual(self.read(),[])
        self.source(sample())
        other=self.fx.root/"other.json"
        path.replace(other)
        os.link(other,path)
        self.assertEqual(self.read(),[])

    def test_role_export_round_trip_and_cached_retry(self):
        f=self.fx
        f.scope=self.profile["scope"]
        self.source(sample())
        d,kwargs=b.report(self.folder,f.scan(),"review",fx.READY,self.profile,"unknown")
        self.assertEqual(d["work_record"]["results"][0]["valid_added"],2)
        self.assertIsNone(d["product"])
        client=fx.Fake()
        wf.record(f.root/"target.json",{})
        def stage():
            with patch.object(p,"Client",return_value=client),redirect_stdout(io.StringIO()) as out:
                b.deliver(f.root,self.folder,"review",f.scan(),fx.READY,d,kwargs,"unknown")
            self.assertNotIn("work_record",out.getvalue())
            return audit.decode(out.getvalue())["status"]
        self.assertEqual((stage(),stage(),client.writes),("verified","cached",1))
        remote=client.get("review",p.BRANCH)[0]["data"]
        self.assertEqual(remote,d)
        for s in (fx.LEAK,"aggregate.json","stats","work_sources"):
            self.assertNotIn(s,json.dumps(remote))
        self.assertIsNone(client.get("engine",p.BRANCH)[0])
        self.assertEqual(f.stats["bytes"],0)

    def test_size_fallback_preserves_original_stage(self):
        a=self.fx.scan()
        base=p.compact(a,"engine",fx.READY)
        del base["work_record"]
        cap=len(json.dumps(dict(data=base,sent_at="2000-01-01T00:00:00+00:00"),indent=2))+1
        with patch.object(p,"MAX_BYTES",cap):
            self.assertEqual(p.compact(a,"engine",fx.READY),base)
