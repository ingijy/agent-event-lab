"""No live sessions. Use the same parser, boundary and aggregate as ordinary work."""
from pathlib import Path
from unittest.mock import patch
import json
import sys
import unittest

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import boundary
import guardian
import native
import progress
import rollout
import test_observer as fx
from test_work import record


def at(s):
    return native.stamp(native.ms(fx.T0)+s*1000)


class Rollout(unittest.TestCase):
    def setUp(self):
        f=self.f=fx.Observer()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.scope["roots"]={"review":fx.A}
        self.folder=f.root/"review"
        self.folder.mkdir()
        self.cfg=dict(role="review",scope=f.scope,decision_source="result.json")

    def pending(self):
        v=self.f.scan()
        v["lanes"]["review"]["observed_boundaries"]=[
            dict(kind=k,collector=fx.READY,at=at(1),pin="a"*40) for k in ("observer_check","brief_check")]
        return v

    def test_routine_round_trip_and_actual_followup(self):
        from test_audit import SYNC
        from contextlib import redirect_stdout
        import io
        f=self.f
        native.save(self.folder/"local.json",self.cfg)
        revision="d"*40
        pref=dict(SYNC,role="review",base=fx.READY,observed=revision,scope="preferences_only",
                  routine="team",program_status="unchanged")
        buf=io.StringIO()
        with patch.object(boundary,"HERE",f.root/"versions"/fx.READY),redirect_stdout(buf), \
                patch.object(boundary.policy.Reader,"__init__",return_value=None), \
                patch.object(boundary.policy.Reader,"inspect",return_value=pref):
            self.assertEqual(boundary.observe(f.root,self.folder,"check","review","unknown",False),0)
        self.assertEqual(json.loads(buf.getvalue())["focus"],boundary.policy.FOCUS["team"])
        cmd="python -I -B -S -X utf8 guardian.py check --root . --role review"
        def log(sec):
            return fx.line("event_msg",sec,type="item_completed",thread_id=fx.A,item=dict(type="CommandExecution",
                           id="seen-"+str(sec),command=cmd.split(),exit_code=0,cwd=str(f.root),
                           aggregated_output=buf.getvalue()))
        with f.a.open("ab") as stream:
            stream.write(log(7)+fx.line("response_item",8,type="function_call",name="followup_task",call_id="x1",
                        arguments="{}")+fx.line("response_item",9,type="function_call_output",call_id="x1",output="")
                        +fx.call(fx.A,10,"tick",5,10))
        row=dict(bootstrap="b"*64,manifest="a"*64,selected=fx.READY,archive=True,
                 full=False,state="review_required",candidate="e"*40)
        with patch.object(native,"ROOT",f.root/"versions"/fx.READY):
            view=f.scan()
            def render():
                return boundary.report(self.folder,view,"review",fx.READY,self.cfg,"review_required",stage=True)[0]
            with patch.dict(boundary.os.environ,AEL51_STAGE=json.dumps(row)):
                doc=render()
                self.assertEqual(doc,render())
            out=rollout.check(dict(data=doc),"review",fx.READY,bootstrap="b"*64,routine=revision)
            self.assertEqual(out["shown_focus"],"team")
            self.assertEqual(out["after_check"]["continued"],1)
            self.assertEqual(out["after_check"]["spawned"],0)
            self.assertEqual(out["bootstrap"],"matched")
            self.assertNotIn("shown_focus",rollout.check(dict(data=doc),"review",fx.READY,routine="a"*40))
            pending=rollout.check(dict(data=doc),"review","e"*40,routine=revision)
            self.assertEqual((pending["program"],pending["candidate"]),("different","review_required"))
            self.assertNotIn("after_check",pending)
            self.assertNotIn(fx.LEAK,json.dumps(doc))
            with patch.dict(boundary.os.environ,AEL51_STAGE=json.dumps(dict(row,extra=fx.LEAK))):
                self.assertNotIn("maintenance",render()["management"])
            with f.a.open("ab") as stream:
                stream.write(log(11))
            view=f.scan()
            self.assertNotIn("behavior",render()["management"])

    def test_bootstrap_through_verified_stage_no_duplicate_upload(self):
        import os
        import base64
        from contextlib import closing,redirect_stdout
        import io
        root=self.f.root
        versions=root/"versions"
        path=versions/fx.READY
        path.mkdir(parents=True)
        for name in (*guardian.MODULES,"release.json"):
            (path/name).write_bytes((HERE/name).read_bytes())
        digest=guardian.sha((path/"release.json").read_bytes())
        with closing(guardian.store(versions)) as db:
            guardian.switch(versions,db,None,dict(commit=fx.READY,manifest=digest,protocol=guardian.SPEC,
                            test_digest="1"*64,reviewed=True,checks_passed=True))
        (root/"previous").mkdir()
        (root/"previous"/"auto-archive-v1").write_bytes(b"enabled")
        native.save(root/"target.json",{})
        native.save(self.folder/"local.json",self.cfg)
        client=fx.Fake()
        view=self.f.scan()
        def run(args,*,timeout,env):
            self.assertEqual(args[-4:], ["stage","review","current","active"])
            with patch.dict(os.environ,env),patch.object(boundary,"HERE",path), \
                    patch.object(progress,"Client",return_value=client),patch.object(boundary,"update",return_value=view), \
                    patch.object(boundary,"optional_reference",return_value=None):
                return boundary.execute(root,"stage","review","current",False)
        argv=["guardian.py","stage","--root",str(root),"--role","review"]
        found=dict(status="current",seen=fx.READY)
        with patch.object(sys,"argv",argv),patch.object(guardian,"discover",return_value=found), \
                patch.object(guardian.subprocess,"call",side_effect=run),redirect_stdout(io.StringIO()):
            self.assertEqual(guardian.cli(),0)
            self.assertEqual(guardian.cli(),0)
            (root/"STOP-review").touch()
            self.assertEqual(guardian.cli(),2)
        self.assertEqual(client.writes,1)
        raw=base64.b64decode(next(iter(client.slots.values()))["content"])
        actual=json.loads(raw)["data"]["management"]["maintenance"]
        self.assertEqual(actual,dict(bootstrap=guardian.sha((HERE/"guardian.py").read_bytes()),manifest=digest,
                        selected=fx.READY,archive=True,full=False,candidate=fx.READY,state="current"))

    def test_candidate_files_match_manifest_and_discovery_only_stages(self):
        app=fx.Releases()
        self.addCleanup(app.doCleanups)
        app.setUp()
        app.blobs={name:(HERE/name).read_bytes() for name in guardian.MODULES}
        app.manifest=(HERE/"release.json").read_bytes()
        self.assertEqual(app.manifest,guardian.manifest(app.blobs))
        self.assertEqual(guardian.discover(app.root,app.db,app.fake)["status"],"review_required")
        self.assertEqual(guardian.active(app.db),(None,None))
        self.assertTrue(guardian.discover(app.root,app.db,app.fake)["cached"])

    def test_resumption_is_conditional_even_when_cached_or_compressed(self):
        core=json.loads((HERE/"restore.core.json").read_bytes())
        for state in ("no_open","revision","replied"):
            work=boundary.advice("review",dict(exchange=state,interval=None))
            for s in (work["next"],boundary.shorter(work,"review")["next"],core["review"]):
                for key in ("不足以休眠","独立","统一回放","无增益可停","重启条件","勿轮询"):
                    self.assertIn(key,s)
            self.assertIn("暂停",work["next"])
            self.assertTrue(native.has_work(dict(work=work)))
        for state in ("claimed","submitted","verify"):
            s=boundary.advice("review",dict(exchange=state,interval=None))
            self.assertNotIn("统一回放",s["next"])
            if state=="submitted":
                self.assertIn("是否受理",s["next"])
        for flag in ("STOP","STOP-review"):
            marker=self.f.root/flag
            marker.touch()
            with self.assertRaises(ValueError):
                boundary.observe(self.f.root,self.folder,"check","review","unknown",False)
            marker.unlink()

    def test_latest_cycle_not_an_earlier_pair_or_a_new_revision(self):
        v=self.pending()
        events=v["lanes"]["review"]["observed_boundaries"]
        events.extend(dict(kind=k,collector=fx.READY,at=at(2),pin=None)
                      for k in ("observer_stage","brief_stage"))
        pref=dict(role="review",release=fx.READY,ready="a"*40,status="cached",program_status="unchanged")
        def emit():
            return progress.compact(v,"review",fx.READY,preference=pref,program="review_required")
        doc=emit()
        out=doc["management"]["rollout"]
        self.assertEqual([out[k] for k in ("cycle","brief","preference")],["paired"]*3)
        self.assertEqual(out["restore"],"unknown")
        self.assertEqual(progress.rollout(doc,"review","b"*40)["cycle"],"unknown")
        self.assertEqual(progress.rollout(doc,"review",fx.READY,ready="b"*40)["preference"],"unknown")
        self.assertEqual(doc["as_of"],at(6))  # the synthetic worker also responds
        self.assertEqual(progress.rollout(doc,"review",fx.READY,since=at(7))["program"],"older_sample")
        with self.assertRaises(ValueError):
            progress.rollout(doc,"engine",fx.READY)
        events.append(dict(events[0],at=at(3)))
        fresh=emit()["management"]["rollout"]
        self.assertEqual((fresh["cycle"],fresh["brief"]),("check_only","unknown"))
        self.assertEqual(fresh["preference"],"prepared")
        events.append(dict(events[0],at=at(4),collector="b"*40))
        events.append(dict(events[2],at=at(5)))
        self.assertEqual(progress.rollout(emit(),"review",fx.READY)["cycle"],"unknown")

    def test_old_delivery_and_same_version_without_bound_installs_do_not_carry_over(self):
        self.f.scope["roots"]={"engine":fx.A}
        v=self.f.scan()
        v["lanes"]["engine"]["observed_boundaries"]=[
            dict(kind="observer_check",at=at(2),collector=fx.READY,pin="a"*40)]
        product=dict(version="0.1.0.dev1",rule="a"*40,archive="f"*16,sealed=at(2),
                     attempts=2,passed=2,result="checks_passed",finished=at(3),delivered=at(4),direct_links=2)
        def check(p=product,before=True):
            doc=progress.compact(v,"engine",fx.READY,preflight="passed",before_install=before,product=p)
            return doc["management"]["rollout"]["install"]
        self.assertEqual(check(),"delivered")
        self.assertEqual(check(dict(product,sealed=at(1))),"unknown")
        self.assertEqual(check(dict(product,delivered=None)),"unknown")
        self.assertEqual(check(before=False),"unknown")

    def test_only_completed_independent_interval_supports_output(self):
        v=self.pending()
        row=dict(role="review",kind="replay",at=at(3),started=at(1),cases=7)
        def check(**more):
            doc=progress.compact(v,"review",fx.READY,summaries=[dict(row,**more)])
            return doc["management"]["rollout"]["independent"]
        self.assertEqual(check(),"unknown")
        interval=dict(covered_from=at(1),covered_to=at(3),open_at_start=0,arrivals=0)
        self.assertEqual(check(**interval),"covered_output")
        self.assertEqual(check(**dict(interval,arrivals=1)),"unknown")
        self.assertEqual(check(**dict(interval,cases=0)),"unknown")
        dataset=dict(interval,kind="dataset",valid=7)
        self.assertEqual(check(**dataset),"unknown")
        self.assertEqual(check(**dataset,valid_added=0),"unknown")
        self.assertEqual(check(**dataset,valid_added=1),"covered_output")
        with self.assertRaises(ValueError):
            check(**dict(interval,covered_from=at(0)))

    def test_sleep_is_not_a_wait_a_child_or_an_explanation(self):
        def tool(name,at_second):
            return fx.line("response_item",at_second,type="function_call",name=name,
                           call_id=name,arguments=fx.LEAK)
        with self.f.b.open("ab") as f:
            f.write(tool("sleep",6))
        with self.f.a.open("ab") as f:
            f.write(tool("wait",4)+tool("wait_agent",5)+fx.call(fx.A,6,"response",5,10))
        def get():
            result=boundary.report(self.folder,self.pending(),"review",fx.READY,self.cfg,"unchanged")[0]
            self.assertNotIn(fx.LEAK,json.dumps(result))
            return result["management"]
        self.assertNotIn("review_wait",get())
        with self.f.a.open("ab") as f:
            f.write(tool("sleep",7)+fx.line("response_item",8,type="function_call_output",
                    call_id="sleep",output=fx.LEAK)+fx.call(fx.A,9,"resumed",5,15))
        info=get()
        self.assertEqual(info["review_wait"],dict(call=dict(at=at(7),returned=at(8))))
        self.assertEqual(info["rollout"]["wait"],"reason_missing")
        def note(reason,ts=7,role="review",**extra):
            row=dict(at=at(ts),reason=reason,resume="input",**extra)
            record(self.folder/"result.json",dict(role=role,decisions=[],wait=row))
            return get()["rollout"]["wait"]
        self.assertEqual(note("blocked"),"reason_missing")
        self.cfg["share_wait"]=True
        self.assertEqual(note("no_package"),"review_needed")
        self.assertEqual(note("work_ready"),"review_needed")
        self.assertEqual(note("blocked"),"reason_reported")
        self.assertEqual(note("no_gain",ts=6),"reason_missing")
        self.assertEqual(note("budget",role="engine"),"reason_missing")
        self.assertEqual(note(fx.LEAK),"reason_missing")
        self.assertEqual(note("paused",text=fx.LEAK),"reason_missing")
        self.assertEqual(note("blocked",ts=10),"reason_missing")

    def test_size_limit_drops_derivations_before_prior_evidence(self):
        v=self.pending()
        data=progress.compact(v,"review",fx.READY)
        del data["management"]["rollout"]
        sample=dict(data=data,sent_at="2000-01-01T00:00:00+00:00")
        cap=len(json.dumps(sample,indent=2,ensure_ascii=False).encode())+1
        with patch.object(progress,"MAX_BYTES",cap):
            self.assertEqual(progress.compact(v,"review",fx.READY),data)

    def test_recompute_without_trusting_a_precomputed_pass(self):
        doc=progress.compact(self.pending(),"review",fx.READY)
        m=doc["management"]
        m["rollout"]={"cycle":"paired","restore":"verified"}
        m["reference_output"]=[dict(at=at(2),collector=fx.READY)]
        out=rollout.check(dict(data=doc),"review",fx.READY)
        self.assertEqual((out["cycle"],out["restore"],out["reference"]),("check_only","unknown","displayed"))
        self.assertNotIn("reference",rollout.check(dict(data=doc),"review","a"*40))
        doc["coverage"]["partial"]=1
        with self.assertRaises(ValueError):
            rollout.check(dict(data=doc),"review",fx.READY)


if __name__=="__main__":
    unittest.main()
