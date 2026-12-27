"""Synthetic upgrade comparisons. No live project, sessions, remote writes or model operations."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit
import boundary as b
import native
import measures
import progress as p
import test_observer as fx
import test_audit as tickets


def stamp(sec):
    return native.stamp(native.ms(fx.T0)+1000*sec)


def meter(count,total=10):
    return dict(calls=count,input=count*(total-2),cached=count,output=2*count,reasoning=count,total=count*total)


def add(*rows):
    return {k:sum(x[k] for x in rows) for k in p.COUNTS}


def window(start=1,total=10):
    return dict(start=stamp(start),check=stamp(start+2),through=stamp(start+4),turn_status="open",usage=meter(2,total),
                after_check=meter(1,total),response=dict(condition="a"*64,usage=meter(1,total)),children=0,commands=3,
                failed_commands=1,retry_after_failure=1,large_reads=0,identical_large=None,binding=fx.LEAK)


def product():
    row=dict(due=3,on_time=3,silent=2,undisturbed=2,questions=4,timely=4,extra=0,restricted=2,withheld=1,pending=1)
    return dict(archive="1"*64,version="1.0.0.dev1",wheel="b"*64,goal="c"*64,tests="d"*64,sealed=stamp(1),
                passed=2,attempts=2,mail=dict(scope="2"*64,marks=["pfr","pfr"]),
                mixed=dict(scope="4"*64,on=row,off=dict(row)),
                series=dict(packages=2,failed_then_repacked=1))


def fixture(role="engine"):
    anchor=dict(role=role,meter=meter(10),until=stamp(5),threads=1,first=stamp(1),since=stamp(0),valid=True)
    base=dict(role=role,schema=1,anchor=anchor,enabled=stamp(7),contract="d"*64,period=window(),ticket=None,
              quality=product() if role=="engine" else None)
    now=dict(period=window(10,6),ticket=None,contract=base["contract"],quality=deepcopy(base["quality"]))
    data=dict(role=role,first_response=stamp(1),last_response=stamp(14),as_of=stamp(14),development=add(anchor["meter"],meter(2,6)),
              management=dict(brief_check_at=stamp(12)),coverage=dict(indexed=1,with_usage=1,thread_match=1),
              product=None,mail_regression=None)
    data["from"]=stamp(0)
    for k in ("no_detail","missing","partial","detached","bad_usage","unparsed","counter_gaps",
              "unconfirmed_parent","snapshot_missing","dup_usage"):
        data["coverage"][k]=0
    if role=="engine":
        now["quality"].update(archive="5"*64,wheel="6"*64,version="1.0.0.dev2",sealed=stamp(11),
                              series=dict(packages=1,failed_then_repacked=0))
        data["product"]=dict(archive="5"*16,version="1.0.0.dev2",sealed=stamp(11),result="checks_passed",
                             passed=2,attempts=2,direct_links=2,delivered=stamp(13))
        data["mail_regression"]={k:{"pass":1,"fail":1,"review":1,"unverified":0} for k in ("on","off")}
    return data,base,now


class Compare(unittest.TestCase):
    def setUp(self):
        self.data,self.base,self.now=fixture()
        self.q=self.now["quality"]

    def report(self):
        result=p.safe_comparison(self.data,dict(base=self.base,current=self.now))
        self.assertNotIn(fx.LEAK,json.dumps(result))
        return result

    def test_raw_decrease_is_not_work_saving(self):
        out=self.report()
        self.assertEqual(out["status"],"observed")
        self.assertIsNone(out["matched_work"])
        self.assertEqual(out["after_minus_before"]["total"],-8)
        self.assertEqual(out["first_check_response"]["saved"]["total"],4)
        self.assertEqual(out["quality"]["status"],"no_demonstrated_gain")
        self.assertEqual(out["quality"]["rework"]["change"],-1)
        self.assertIsNone(out["quality"]["product_token_saving"])
        self.assertIsNone(out["quality"]["agreement"])

    def test_only_work_with_matching_coverage(self):
        self.now["ticket"]=self.base["ticket"]="4"*64
        out=self.report()["matched_work"]
        self.assertEqual((out["total"],out["percent"],out["uncached"],out["output"]),(8,40,8,0))
        self.base["period"]=window(1,5)
        self.assertEqual(self.report()["matched_work"]["percent"],-20)
        self.base["ticket"]="6"*64
        self.assertIsNone(self.report()["matched_work"])
        self.base["ticket"]=self.now["ticket"]="7"*64
        self.now["contract"]=None
        self.assertIsNone(self.report()["matched_work"])

    def test_different_response_context_or_extra_output(self):
        self.now["period"]["response"]["condition"]="c"*64
        self.assertIsNone(self.report()["first_check_response"])
        self.assertEqual(self.report()["unpaired_check_responses"]["after"]["total"],6)
        self.now["period"]["response"]=None
        self.assertIsNone(self.report()["first_check_response"])
        self.assertIsNone(self.report()["unpaired_check_responses"]["after"])

    def test_missing_baseline_for_reads_does_not_imply_savings(self):
        self.now["period"]["large_reads"]=1
        row=self.now["period"]["paired_reads"]=dict(cutoff=stamp(5),reads=1,distinct=1,seen_before=0,pairs=0)
        self.assertNotIn("saved",self.report()["paired_reads"])
        row.update(seen_before=1,pairs=1,before=meter(1,8),after=meter(1,6))
        self.assertEqual(self.report()["paired_reads"]["saved"]["total"],2)
        row["cutoff"]=stamp(6)
        self.assertEqual(self.report()["status"],"invalid_reference")

    def test_same_package_and_same_wheel_distinct(self):
        self.q["wheel"]=self.base["quality"]["wheel"]
        self.assertEqual(self.report()["quality"]["status"],"same_wheel")
        self.base["quality"]=deepcopy(self.q)
        q=self.report()["quality"]
        self.assertEqual(q["status"],"same_package")
        self.assertIsNone(q["rework"])

    def test_changes_of_goal_or_suite_and_missing_fresh_score(self):
        self.q["goal"]="1"*64
        self.assertEqual(self.report()["quality"]["status"],"goal_changed")
        self.q["goal"]="c"*64
        self.q["tests"]="1"*64
        self.assertEqual(self.report()["quality"]["status"],"checks_changed")
        self.q["tests"]="d"*64
        self.q["mail"]["scope"]="a"*64
        r=self.report()["quality"]
        self.assertEqual(r["status"],"partial")
        self.assertIsNone(r["mail"])
        self.assertIsNone(r["unseen_score"])

    def test_lower_cost_does_not_hide_losses(self):
        self.now["ticket"]=self.base["ticket"]="f"*64
        self.q["mail"]["marks"][0]="fpr"
        r=self.report()
        self.assertEqual(r["matched_work"]["total"],8)
        self.assertEqual(r["quality"]["mail"]["on"]["fixed"],1)
        self.assertEqual(r["quality"]["mail"]["on"]["lost"],1)
        self.assertEqual(r["quality"]["status"],"regression_risk")
        self.q["mail"]["marks"][0]="pfr"
        for k in ("on_time","undisturbed","timely","withheld","extra"):
            new=self.q["mixed"]["off"]
            old=new[k]
            new[k]+=1 if k=="extra" else -1
            self.assertEqual(self.report()["quality"]["status"],"regression_risk")
            new[k]=old

    def test_quality_requires_same_settings_and_delivered_package(self):
        self.q["mixed"]["on"].update(withheld=2,pending=0)
        self.assertEqual(self.report()["quality"]["status"],"better_on_measured_cases")
        self.assertEqual(self.report()["quality"]["direction"],"progress_on_old_inputs")
        self.now["linked"]="revision"
        self.assertEqual(self.report()["quality"]["direction"],"investigate")
        self.assertEqual(self.report()["quality"]["same_package_receipts"],1)
        self.assertNotIn("revision",json.dumps(self.report()))
        self.q["mixed"]["on"]["due"]+=1
        self.assertEqual(self.report()["quality"]["status"],"partial")
        self.data["product"]["delivered"]=None
        self.assertEqual(self.report()["quality"]["status"],"delivery_pending")
        self.data["product"].update(passed=0,result="failed")
        self.q["passed"]=0
        self.assertEqual(self.report()["quality"]["status"],"install_failed")

    def test_no_mix_of_current_and_previous_package(self):
        self.q["archive"]="6"*64
        self.assertIsNone(self.report()["quality"])
        self.q["archive"]="5"*64
        self.q["sealed"]=self.data["product"]["sealed"]=stamp(3)
        self.assertEqual(self.report()["quality"]["status"],"outside_window")

    def test_closed_turn_is_separate_from_stage(self):
        self.now["completed"]=dict(window(9,6),turn_status="completed",ended=stamp(14))
        self.assertIsNone(self.report()["last_completed"])
        self.data["management"]["brief_pair"]=dict(check=stamp(11),stage=stamp(12))
        self.now["period"]=None
        completed=self.report()
        self.assertIsNone(completed["after"])
        self.assertEqual(completed["last_completed"]["usage"]["total"],12)
        self.now["completed"]["ended"]=stamp(18)
        self.assertIsNone(self.report()["last_completed"])

    def test_review_does_not_take_engine_credit(self):
        self.data,self.base,self.now=fixture("review")
        self.now["quality"]=product()
        self.now["linked"]="claimed"
        out=self.report()["quality"]
        self.assertIsNone(out["mixed"])
        self.assertNotIn("linked_exchange",out)
        self.assertIsNone(out["rework"])

    def test_missing_counters_bad_cutoff_no_observation(self):
        self.assertEqual(p.safe_comparison(self.data,{"error":True})["status"],"invalid_reference")
        self.data["coverage"]["snapshot_missing"]=1
        self.assertEqual(self.report()["status"],"incomplete")
        self.data["coverage"]["snapshot_missing"]=0
        self.now["period"]["start"]=stamp(6)
        self.assertEqual(self.report()["status"],"crossed_boundary")
        self.now["period"]["usage"]["cached"]=False
        self.assertEqual(self.report()["status"],"invalid_reference")
        self.now["period"]=None
        self.assertEqual(self.report()["status"],"waiting")

    def test_untrusted_input_does_not_reach_answers(self):
        self.now["linked"]=fx.LEAK
        self.now["period"]["turn_status"]=fx.LEAK
        self.assertEqual(self.report()["status"],"invalid_reference")
        self.now["period"]["turn_status"]="open"
        self.assertIsNone(self.report()["quality"])

    def test_ledger_requires_actual_response_links(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Path(folder).resolve()/"sample.db"
            with closing(audit.database(f,"engine","live")) as db:
                audit.operate(db,"begin",dict(ticket=tickets.TICKET,state=tickets.STATE,sync=tickets.SYNC))
                c=dict(tickets.CALL,scope="development",model="gpt-5",effort="high")
                event=dict(ticket=tickets.TICKET,seq=0,result="success",evidence_sha256="c"*64,usage=[c])
                audit.operate(db,"finish",event)
            profile=dict(ledger=str(f))
            w=dict(usage=meter(1),binding="3"*64)
            self.assertIsNone(b.matching_ticket(profile,"engine",w))
            w["binding"]=audit.fingerprint([(native.digest(c["id"]),"gpt-5","high",8,2)])
            self.assertTrue(b.matching_ticket(profile,"engine",w))
            with self.assertRaises(ValueError):
                b.matching_ticket(profile,"review",w)
            w["usage"]=meter(2)
            self.assertIsNone(b.matching_ticket(profile,"engine",w))


def check_events(role,tid,root,got,sec=11):
    command=f"python -I -B -S -X utf8 guardian.py check --root . --role {role}"
    return (fx.line("response_item",sec-1,type="function_call",name="exec",call_id="invoke",arguments="{}")+
            fx.line("event_msg",sec,type="item_completed",thread_id=tid,item=dict(type="CommandExecution",
                id="one-check",command=["pwsh.exe","-Command",command],exit_code=0,status="completed",
                cwd=root.as_uri(),aggregated_output=json.dumps(got,ensure_ascii=False)))+
            fx.line("response_item",sec,type="function_call_output",call_id="invoke",output=fx.LEAK))


class Collector(unittest.TestCase):
    def setUp(self):
        f=self.f=fx.Observer()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.loc=f.root/"installed"
        root=patch.object(native,"ROOT",self.loc/"versions"/fx.READY)
        root.start()
        self.addCleanup(root.stop)
        got=dict(tickets.SYNC,collector=fx.READY,base=fx.READY,scope="preferences_only",
                 work={k:fx.LEAK for k in ("pair","next","quality","cost")})
        with f.a.open("ab") as out:
            out.write(check_events("engine",fx.A,self.loc,got)+fx.call(fx.A,12,"item",5,10))
        f.src.execute("UPDATE threads SET tokens_used=10 WHERE id=?",(fx.A,))
        f.src.commit()
        self.view=f.scan()

    def sample(self):
        return measures.work_window(self.f.db,"engine",fx.READY)

    def test_check_counts_lead_children_and_interleaving(self):
        item=self.sample()
        self.assertEqual(item["usage"]["calls"],3)
        self.assertEqual(item["children"],1)
        self.assertIsNone(item["response"])  # The intervening child launch contaminates this response.
        self.f.db.execute("DELETE FROM marks WHERE kind='child_started'")
        self.assertEqual(self.sample()["response"]["usage"]["calls"],1)
        self.assertNotIn(fx.LEAK,json.dumps(item))
        self.assertIsNone(measures.work_window(self.f.db,"engine","d"*40))
        native.mark(self.f.db,fx.A,"other","file_change",native.ms(stamp(11)))
        self.assertIsNone(self.sample()["response"])
        self.f.db.execute("DELETE FROM marks WHERE kind='brief_check'")
        self.assertIsNone(self.sample())
        self.assertIsNotNone(measures.work_window(self.f.db,"engine",fx.READY,historical=True))

    def test_bad_local_baseline_does_not_expand_export(self):
        item=self.f.root/"upgrade-base.json"
        native.save(item,dict(data={"role":"review"},fingerprint=fx.LEAK))
        value=b.comparison_source(self.f.root,"engine",{},self.view,None,{},None,None)
        self.assertEqual(value,dict(error=True))
        svc=fx.Fake()
        result=p.publish(svc,self.view,"engine",fx.READY,benefit=value)
        data=svc.get("engine",result["commit"])[0]["data"]
        self.assertEqual(data["comparison"]["status"],"invalid_reference")
        self.assertNotIn(fx.LEAK,json.dumps(data))
        self.assertEqual(p.publish(svc,self.view,"engine",fx.READY,benefit=value)["status"],"unchanged")
        self.assertEqual(svc.writes,1)

    def test_only_completed_lead_with_real_pair(self):
        def closed():
            return measures.work_window(self.f.db,"engine",fx.READY,closed=True)
        self.assertIsNone(closed())
        done=dict(collector=fx.READY,role="engine",status="verified",work={k:fx.LEAK for k in ("pair","next","quality","cost")})
        event=fx.line("event_msg",13,type="item_completed",thread_id=fx.A,item=dict(type="CommandExecution",
                    id="stage",command="python -I -B -S -X utf8 guardian.py stage --root . --role engine".split(),
                    exit_code=0,status="completed",cwd=self.loc.as_uri(),aggregated_output=json.dumps(done)))
        with self.f.a.open("ab") as out:
            out.write(event)
        self.f.scan()
        self.assertIsNone(closed())
        with self.f.a.open("ab") as out:
            out.write(fx.call(fx.A,14,"tail",6,16)+fx.line("event_msg",15,type="task_complete",turn_id="one"))
        self.f.src.execute("UPDATE threads SET tokens_used=16 WHERE id=?",(fx.A,))
        self.f.src.commit()
        self.f.scan()
        self.assertEqual(closed()["usage"]["total"],25)
        self.assertEqual(closed()["ended"],stamp(15))
        self.assertIsNone(measures.work_window(self.f.db,"engine","d"*40,closed=True))

    def test_repeated_success_is_not_a_failed_retry(self):
        for pos,rc in enumerate([0,0,1,1,0]):
            native.mark(self.f.db,fx.A,"cmd"+str(pos),"command",native.ms(stamp(5))+pos,
                        value=json.dumps([fx.LEAK,"read",8300,rc,"e"*32]))
        item=self.sample()
        self.assertEqual((item["commands"],item["failed_commands"],item["retry_after_failure"]),(6,2,2))
        self.assertEqual(item["identical_large"],4)
        self.assertNotIn(fx.LEAK,json.dumps(item))


    def test_read_pairs_pin_command_output_route_and_one_response(self):
        db=self.f.db
        def ts(sec):return native.ms(stamp(sec))
        def matched():return measures.paired_reads(db,"engine",ts(16),ts(18),ts(25))
        for sec in (13,20):
            uid=str(sec)
            native.mark(db,fx.A,uid,"command",ts(sec),value=json.dumps([fx.LEAK,"read",8300,0,"b"*32]))
            db.execute("INSERT INTO actions VALUES(?,?,?,?,?,?,?)",(fx.A,uid,"exec",ts(sec)-100,ts(sec),"returned",None))
            db.execute("INSERT INTO usage VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (uid,fx.A,native.digest("one"),ts(sec+1),"gpt-5","high",6,1,2,0,8,16))
        self.assertEqual(matched()["pairs"],1)
        self.assertNotIn(fx.LEAK,json.dumps(matched()))
        self.assertIsNone(measures.paired_reads(db,"review",ts(16),ts(18),ts(25)))
        db.execute("UPDATE usage SET effort='low' WHERE rid='20'")
        self.assertEqual(matched()["pairs"],0)
        db.execute("UPDATE marks SET value=? WHERE id='20'",(json.dumps([fx.LEAK,"read",8300,0,"c"*32]),))
        self.assertEqual(matched()["seen_before"],0)


class ReceiptInputs(unittest.TestCase):
    def setUp(self):
        import test_work as cases
        f=self.f=cases.Work()
        self.addCleanup(f.doCleanups)
        f.setUp()
        folder=self.folder=f.build_old()
        manifest=audit.decode((folder/"actual.json").read_bytes())
        manifest["judges"].update(trace="2"*64,timing="3"*64)
        manifest["inputs"]["shift"]["expected.json"]="4"*64
        for mode in ("on","off"):
            tag="shift-"+mode
            base=folder/tag
            (base/"case-001").mkdir(parents=True)
            data=dict(method="rule_first",slots=1,allow_once=mode=="on",install=f.package["version"])
            counts=dict(received=2,answers=1,alerts=1,unanswered=0)
            events=[dict(printed_ns=4,kind="push",text=fx.LEAK),dict(printed_ns=6,kind="answer",text=fx.LEAK)]
            record="case-001/observed.json"
            dig=cases.record(base/record,dict(data,terminal=events,summary=counts))
            rows=[dict(counts,id=fx.LEAK,number=1)]
            raw=cases.record(base/"results.json",dict(data,rows=rows,input=cases.WHEEL))
            manifest["rows"].append(dict(name=tag,ok=True,exit=0,verified=True,records={record:dig,"results.json":raw}))
            case=dict(id=fx.LEAK,push=[dict(step=1,index=1,write_ns=4,outcome="in")],extra=[],
                      quiet=[dict(step=2,hits=[],outcome="quiet")],answers=[dict(step=3,action="withhold",
                      outcome="review",timing="in",received=dict(index=2,write_ns=6,answer=fx.LEAK))])
            cases.record(folder/(tag+"-result.json"),dict(cases=[case],extra=0,push={"in":1},
                        quiet={"quiet":1},replies={"in":1}))
        cases.record(folder/"actual.json",manifest)

    def read(self):
        f=self.f
        return b.mixed_receipts(f.profile,f.spec,f.identity,f.package)

    def test_do_not_infer_denial_from_review(self):
        rec=self.read()
        self.assertEqual((rec["on"]["restricted"],rec["on"]["withheld"],rec["on"]["pending"]),(1,0,1))
        self.assertNotIn(fx.LEAK,json.dumps(rec))
        file=self.folder/"shift-off-result.json"
        report=audit.decode(file.read_bytes())
        report["cases"][0]["push"][0]["write_ns"]=8
        native.save(file,report)
        with self.assertRaises(ValueError):
            self.read()

    def test_unchanged_counts_on_a_different_observation_are_not_proof(self):
        self.read()
        file=self.folder/"shift-on"/"case-001"/"observed.json"
        file.write_bytes(file.read_bytes()+b" ")
        with self.assertRaises(ValueError):
            self.read()


if __name__=="__main__":
    unittest.main()
