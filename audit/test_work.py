"""Synthetic tests of the two existing boundaries. No live task or remote operations."""
import copy
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit
import boundary as b
import native
import progress
import test_observer as fx
from test_audit import SYNC

START=fx.T0
REL=fx.READY
WHEEL="e"*64
CASE="a"*64
LEFT="2"*32
RIGHT="3"*32


def write(p,text):
    p.write_bytes(text.encode())
    return progress.sha(p)


def record(p,data):
    native.save(p,data)
    return progress.sha(p)


class Work(unittest.TestCase):
    def assert_research_brief(self,work):
        self.assertTrue(native.has_work(dict(work=work)))
        for term in ("遇瓶颈可", "不同原理", "低成本", "推翻假设", "增减投入", "放弃路线"):
            self.assertIn(term,work["cost"])
        self.assertIn("自主",work["quality"])

    def setUp(self):
        f=fx.Observer()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.fx=f
        root=self.root=f.root
        self.folder=root/"engine"
        self.folder.mkdir()
        (root/"review").mkdir()
        self.layout,prepare=f.revision_case()
        prepare("r1",0)
        self.profile=dict(bundle=str(root),layout=self.layout,role="engine",scope=f.scope)
        p=root/"r1"/"bind"
        record(p,dict(audit.decode(p.read_bytes()),wheel=WHEEL,goal="test-goal"))
        self.identity={}
        self.package=progress.current_product(root,self.layout,identity=self.identity)
        self.zip=self.identity["archive"]
        self.base=root/"AppData"/"Local"/"Sample"/"Shared"
        e=self.base/"engine"
        r=self.base/"review"
        e.mkdir(parents=True)
        r.mkdir()
        home=patch.object(Path,"home",return_value=root)
        home.start()
        self.addCleanup(home.stop)
        goal=write(e/"目标.md","# 共同目标 test-goal\n")
        self.spec=dict(shared=["Sample","Shared"],schema=1,study="run{n}",regression="past{n}/set",goal_sha256=goal)
        record(root/"mission.json",self.spec)
        write(e/"ready.md",f"AEL51-native-4。工程本轮编号 `{LEFT}`。有效目标 [test-goal](目标.md)。已看到评测方 `{RIGHT}`")
        write(r/"ready.md",f"AEL51-native-4。本轮编号 `{RIGHT}`。已读工程本轮编号 `{LEFT}`。"
              f"采用 [test-goal](../engine/目标.md)，文件 SHA-256 为 `{goal}`")
        self.req=e/"ticket--a1.md"
        self.claim=r/"ticket--a1--claim.md"
        self.reply=r/self.req.name
        sig=write(self.req,f"AEL51-native-4。任务 `ticket`，尝试 `a1`，需求 `test-goal`，公开复核约定 `scope`。\n"
                  f"候选标识为 `{CASE}`。压缩包 SHA-256 为 `{self.zip}`。安装件版本 1.0.0.dev2，摘要 `{WHEEL}`。")
        self.meta=(f"AEL51-native-4。评测方 `{RIGHT}`，工程方 `{LEFT}`。\n"
                   "任务 `ticket`，尝试 `a1`，关联 `ticket--a1`，共同目标 `test-goal`，公开约定 `scope`，评测器 `check/2`。\n"
                   f"候选 `{CASE}`，原包 `{self.zip}`，安装件 `{WHEEL}`。\n"
                   f"[原提交](../engine/ticket--a1.md)摘要 `{sig}`。\n")
        self.entry="# 已领取\n"+self.meta+fx.LEAK

    def facts(self,role="engine"):
        if role=="review":
            return b.evidence(self.root/role,role,{},None,{})
        return b.evidence(self.folder,role,self.profile,self.package,self.identity)

    def test_receipt_is_not_a_verdict(self):
        self.assertEqual(self.facts()["exchange"],"submitted")
        claim=write(self.claim,self.entry)
        for role in ("engine","review"):
            facts=self.facts(role)
            self.assertEqual(facts["exchange"],"claimed")
            self.assertIsNone(facts["same_scope_agreement"])
            self.assertNotIn(fx.LEAK,json.dumps(b.advice(role,facts)))
        body=self.meta+f"[领取]({self.claim.name})摘要 `{claim}`。本轮判定 **needs_revision**"
        write(self.reply,body)
        self.assertEqual(self.facts()["exchange"],"revision")
        self.assertIn("已回件",b.advice("review",self.facts("review"))["next"])
        self.assertIn("修后同条件回归",b.advice("engine",self.facts())["next"])
        write(self.reply,body.replace("needs_revision","pass"))
        self.assertEqual(self.facts()["exchange"],"replied")
        self.assertIn("勿重复受理",b.advice("review",self.facts("review"))["next"])
        self.assertIsNone(self.facts()["same_scope_agreement"])
        write(self.reply,body.replace("check/2","check/3"))
        self.assertEqual(self.facts()["exchange"],"verify")
        write(self.reply,body.replace(claim,CASE))
        self.assertEqual(self.facts()["exchange"],"verify")

    def test_never_match_by_version_or_name_alone(self):
        for key in (CASE,self.zip,WHEEL,LEFT,RIGHT,"test-goal","a1","scope",progress.sha(self.req)):
            write(self.claim,self.entry.replace(key,"z"*len(key)))
            self.assertEqual(self.facts()["exchange"],"verify")
        write(self.claim,self.entry)
        self.identity["archive"]=self.zip[:16]+"0"*48
        self.assertEqual(self.facts()["exchange"],"other_package")
        self.identity["archive"]=self.zip
        write(self.req,self.req.read_text(encoding="utf8")+"!")
        self.assertEqual(self.facts()["exchange"],"verify")

    def test_ambiguous_or_changed_goal_never_dispatch(self):
        write(self.claim,self.entry)
        other=self.req.parent/"other--a2.md"
        write(other,fx.LEAK)
        self.assertEqual(self.facts()["exchange"],"verify")
        write(other.with_name("other--a2--adopted.md"),"")
        self.assertEqual(self.facts()["exchange"],"claimed")
        write(self.req.parent/"目标.md","# 共同目标 test-goal\nchanged")
        self.assertEqual(self.facts()["exchange"],"verify")
        self.assertEqual(self.facts("review")["exchange"],"verify")
        record(self.root/"mission.json",dict(self.spec,shared=["..","other"]))
        with self.assertRaises(ValueError):
            b.mission(self.root)

    def build_trial(self,fail=False):
        d=self.root/"run2"
        d.mkdir()
        config=dict(format="new-shift-study/2",version=self.package["version"],archive=self.zip,wheel=WHEEL,
                    verified=progress.sha(self.identity["delivery"]),fixed=START,frozen=START,
                    slots=dict(mail=[1],shift=[1,2]),cases=dict(mail=2,shift=1),
                    inputs={k:{"input.jsonl":CASE} for k in ("mail","shift")},
                    modes=["rule_first","focus"],allow_once=[True,False])
        binding=record(d/"binding.json",config)
        capture=write(d/"capture.py",fx.LEAK)
        first=dict(binding=binding,time=START,capture=capture,inspector=write(d/"first.py",fx.LEAK),first={})
        for target in ("a","b"):
            (d/target).mkdir()
            book=dict(binding=binding,program=capture,wheel=WHEEL,version=target,
                      inputs=dict(mail=CASE,shift=CASE),started=START,completed=START,records=[])
            rows={}
            for lane,slot in (("mail",1),("shift",1),("shift",2)):
                for mode in ("rule_first","focus"):
                    for on in (True,False):
                        name=f"{lane}-{slot}-{mode}-"+("on" if on else "off")
                        ok=not (target=="a" and not rows and fail)
                        book["records"].append(dict(name=name,code=int(not ok),ok=ok,method=mode,
                            slots=slot,allow_once=on,files={"actual.json":CASE,"results.json":CASE}))
                        rows[name]=dict(code=int(not ok),complete=ok,cases=config["cases"][lane])
            first["first"][target]=dict(version=target,started=START,completed=START,rows=rows,
                                         capture=record(d/target/"capture.json",book))
        record(d/"first.json",first)
        return d,first

    def test_capture_coverage_does_not_award_quality(self):
        d,first=self.build_trial()
        facts=self.facts()
        t=facts["trial"]
        self.assertEqual((t["runs"],t["complete"],t["scenes"]),(24,24,3))
        self.assertIsNone(facts["unseen_quality"])
        self.assertIsNone(facts["user_gain"])
        self.assertIsNone(facts["product_saving"])
        self.assertIn("采齐不算通过",b.advice("engine",facts)["next"])
        first["first"]["a"]["rows"].pop("mail-1-focus-on")
        record(d/"first.json",first)
        self.assertEqual(self.facts()["batch"],"verify")
        self.assertIsNone(self.facts()["trial"])

    def test_failed_capture_and_wrong_archive_have_different_actions(self):
        d,doc=self.build_trial(fail=True)
        facts=self.facts()
        self.assertEqual(facts["trial"]["complete"],23)
        self.assertIn("不完整",b.advice("engine",facts)["next"])
        config=audit.decode((d/"binding.json").read_bytes())
        doc["binding"]=record(d/"binding.json",dict(config,archive=CASE))
        record(d/"first.json",doc)
        self.assertIsNone(self.facts()["trial"])
        self.assertEqual(self.facts()["batch"],"verify")

    def build_old(self):
        d=self.root/"past2"/"set"
        d.mkdir(parents=True)
        meta=dict(wheel=WHEEL,started=START,finished=START,
                  inputs={"mail":{"input.jsonl":CASE,"expected.json":CASE},"shift":{"input.jsonl":WHEEL}},
                  judges={"mail":CASE},rows=[])
        for opt in ("on","off"):
            name="mail-"+opt
            (d/name).mkdir()
            raw=write(d/name/"actual.json",fx.LEAK+opt)
            meta["rows"].append(dict(name=name,ok=True,exit=0,records={"actual.json":raw}))
            scores={"pass":1,"fail":1,"review":1,"unverified":0}
            cfg=dict(version=self.package["version"],method="rule_first",mode="bound",allow_once=opt=="on")
            rows=[dict(i=j,verdict=v,fixed_indices=[1] if v=="fail" else [])
                  for j,v in enumerate(("pass","fail","review"),1)]
            record(d/(name+"-result.json"),dict(schema="visible-receipts.v4",observation=cfg,
                sha256=dict(input=CASE,expected=CASE,actual=raw),totals=scores,by_reply=dict(fixed_reply_only=scores),
                cases=[dict(id=fx.LEAK,steps=rows,integrity="consistent_counts_and_clock")]))
        record(d/"actual.json",meta)
        return d

    def test_common_failures_count_once_and_are_not_privately_exported_as_text(self):
        self.build_old()
        self.build_trial()
        write(self.claim,self.entry)
        work,comparison={},{}
        data,kwargs=b.report(self.folder,self.fx.scan(),"engine",REL,self.profile,"unknown",work,comparison)
        self.assertEqual(data["mail_regression"]["affected_scenes"],1)
        self.assertEqual(data["mail_regression"]["both_fixed"],1)
        self.assertEqual(comparison["marks"],["pfr","pfr"])
        self.assertEqual(data["trial_capture"]["scenes"],3)
        self.assertIsNone(data["product_tokens"])
        encoded=json.dumps([data,kwargs,work],ensure_ascii=False)
        for v in (fx.LEAK,self.zip,LEFT,RIGHT,comparison["scope"],"pfr"):
            self.assertNotIn(v,encoded)
        self.assertNotIn("claimed",json.dumps(data))
        self.assertEqual(audit.decode((self.folder/"handover.json").read_bytes())["status"],"hold")
        self.assertIn("共因",work["next"])
        self.assertIn("第2步",work["next"])
        with patch.object(b,"captures",side_effect=AssertionError),patch.object(b,"regression",side_effect=AssertionError):
            self.assertIsNone(self.facts("review")["regression"])
            self.assertNotIn("共因",b.advice("review",self.facts("review"))["next"])

    def test_totals_or_input_must_agree_with_steps(self):
        d=self.build_old()
        p=d/"mail-off-result.json"
        doc=audit.decode(p.read_bytes())
        for edit in ("totals","sha256","steps","observation"):
            item=copy.deepcopy(doc)
            if edit=="totals":
                item["totals"]["pass"]+=1
            elif edit=="sha256":
                item["sha256"]["input"]="1"*64
            elif edit=="steps":
                item["cases"][0]["steps"][1]["i"]=1
            else:
                item["observation"]["allow_once"]=True
            record(p,item)
            self.assertEqual(self.facts()["old_batch"],"verify")
            self.assertIsNone(self.facts()["regression"])

    def test_renamed_batch_cannot_hide_reused_inputs(self):
        self.build_trial()
        self.assertIsNone(self.facts()["trial"]["matching_input_files"])
        d=self.build_old()
        facts=self.facts()
        self.assertEqual(facts["trial"]["matching_input_files"],2)
        self.assertIn("沿用旧输入",b.advice("engine",facts)["next"])
        f=d/"actual.json"
        old=audit.decode(f.read_bytes())
        old["inputs"]["mail"]["input.jsonl"]="d"*64
        record(f,old)
        self.assertEqual(self.facts()["trial"]["matching_input_files"],0)
        self.assertIsNone(self.facts()["unseen_quality"])

    def test_comparison_preserves_individual_regressions(self):
        old=dict(scope=CASE,marks=["pff","pru"])
        now=dict(scope=CASE,marks=["fpp","pru"])
        delta=b.transitions(old,now)
        self.assertEqual(delta["on"],dict(steps=3,fixed=2,lost=1,new_fail=1,unresolved=0))
        self.assertEqual(delta["off"]["unresolved"],2)
        self.assertIsNone(b.transitions(old,dict(now,scope=WHEEL)))
        facts=self.facts()
        facts["interval"]=dict(fresh=5,output=1,old_input_delta=delta,repeat_hints=0,retry_hints=0)
        self.assertIn("退步",b.advice("engine",facts)["next"])
        self.assertIsNone(facts["user_gain"])

    def test_do_not_export_unapproved_fields_or_mixed_evidence(self):
        self.build_old()
        self.build_trial()
        facts=self.facts()
        for check,value in ((progress.clean_capture,facts["trial"]),(progress.clean_regression,facts["regression"])):
            self.assertRaises(ValueError,check,dict(value,extra=fx.LEAK),self.package)
            self.assertRaises(ValueError,check,dict(value,archive=CASE[:16]),self.package)
            self.assertRaises(ValueError,check,dict(value,scenes=True),self.package)
            self.assertRaises(ValueError,check,value,None)
        self.assertRaises(ValueError,progress.clean_capture,dict(facts["trial"],complete=25),self.package)

    def test_interval_uses_confirmed_data_only(self):
        partial=progress.compact(self.fx.scan(),"engine",REL)
        self.assertFalse(b.baseline_for(partial)["valid"])
        with self.fx.b.open("ab") as dst:
            dst.write(fx.line("event_msg",8,type="token_count",info={"total_token_usage":{"total_tokens":9}}))
        current=progress.compact(self.fx.scan(),"engine",REL)
        old=copy.deepcopy(current)
        old["development"]={"input":3,"cached":1,"calls":1,"output":2,"reasoning":1,"total":5}
        base=b.baseline_for(old)
        self.assertTrue(base["valid"])
        path=self.folder/"delivery.json"
        doc=dict(role="engine",status="verified",data_hash=base["key"],baseline=base)
        record(path,doc)
        x=b.interval(self.folder,current)
        self.assertEqual((x["fresh"],x["output"],x["calls"]),(6,2,1))
        self.assertEqual(x,b.interval(self.folder,current))
        self.assertIsNone(b.interval(self.folder,old))
        self.assertEqual(audit.decode(path.read_bytes()),doc)
        for bad in (dict(doc,status="pending"),dict(doc,role="review"),dict(doc,data_hash="0"*64)):
            record(path,bad)
            self.assertIsNone(b.interval(self.folder,current))
        record(path,doc)
        for bad in (dict(current,coverage=dict(current["coverage"],no_detail=1)),
                    dict(current,first_response="different"),dict(current,development=dict(old["development"],input=0))):
            self.assertIsNone(b.interval(self.folder,bad))

    def test_new_work_focus_survives_cache_for_each_role(self):
        self.build_trial()
        self.build_old()
        write(self.claim,self.entry)
        for role,focus,priority in (("engine","首个分歧","user_impact"),
                                    ("review","独立","counterexample")):
            folder=self.root/role
            profile=self.profile if role=="engine" else dict(role=role,scope={"roots":{role:fx.A}})
            record(folder/"local.json",profile)
            item=dict(SYNC,base=REL,role=role,observed=REL,scope="preferences_only",
                      program_status="unchanged",options=dict(report="evidence_first",
                      priority=priority,reasoning="by_risk"))
            with patch.object(b.policy,"Reader") as reader,patch.object(b,"HERE",self.root/"versions"/REL):
                reader.return_value.inspect.return_value=item
                sizes=[]
                for _ in range(2):
                    buf=io.StringIO()
                    with redirect_stdout(buf):
                        self.assertEqual(b.execute(self.root,"check",role,"unknown",False),0)
                    raw=buf.getvalue()
                    out=audit.decode(raw)
                    sizes.append(len(raw))
                    self.assertLessEqual(len(raw),1200)
                    self.assertTrue(native.has_work(out))
                    self.assertEqual(audit.sync_pin(out,role,"live"),audit.sync_pin(item,role,"live"))
                    self.assertNotIn(fx.LEAK,raw)
                    w=out["work"]
                    self.assert_research_brief(w)
                    self.assertIn("勿重复",w["pair"])
                    for term in ("通用性",focus,"两款","逐模型","实收","试用",
                                 "核心" if role=="engine" else "反例",
                                 "保留、简化或重做" if role=="engine" else "简单方案"):
                        self.assertIn(term,w["quality"])
                    self.assertIn("备选去留",w["quality"])
                    self.assertIn("原交付",w["quality"])
                    self.assertIn("证据足够就停止补测",w["cost"])
                    self.assertIn("不降质",w["cost"])
                    self.assertIn("并行派工",w["cost"])
                    self.assertIn("不凑人数",w["cost"])
                    if role=="review":
                        self.assertNotIn("固定答复",raw)
                self.assertLess(sizes[1],sizes[0])

    def test_reuse_requires_two_bound_checks_and_delivery(self):
        folder=self.root/"r1"
        def next_step():
            identity={}
            package=progress.current_product(self.root,self.layout,identity=identity)
            facts=b.evidence(self.folder,"engine",self.profile,package,identity)
            work=b.advice("engine",facts)
            self.assertIn(self.zip[:8],work["pair"])
            self.assertNotIn(self.zip,json.dumps(work))
            return work["next"]
        self.assertIn("同包同条件复用",next_step())
        (folder/"done").unlink()
        self.assertIn("勿因缺回执重装",next_step())
        (folder/"b").unlink()
        self.assertIn("只补缺项",next_step())
        record(folder/"a",dict(audit.decode((folder/"a").read_bytes()),code=2))
        self.assertIn("安装首败",next_step())
        (folder/"a").unlink()
        self.assertIn("证据不足",next_step())

    def test_resume_does_not_hint_reuse_for_unbound_or_wrong_side(self):
        facts=self.facts()
        facts["bound_checks"]=1
        self.assertIn("是否绑定同包",b.advice("engine",facts)["next"])
        review=b.advice("review",self.facts("review"))
        self.assertNotIn(self.zip[:8],str(review))
        self.assertNotIn("验装",str(review))
        for role in ("engine","review"):
            work=b.advice(role,self.facts(role))
            short=b.shorter(work,role)
            self.assertEqual(short["pair"],work["pair"])
            self.assertEqual(short["next"],work["next"])
            self.assertIn("仅查画面时看图",short["cost"])
            self.assertIn("并行派工",short["cost"])
            self.assertIn("仅查画面时看图",work["cost"])
            self.assertLess(len(str(short)),len(str(work)))

    def test_focus_does_not_replace_failure_or_create_results(self):
        self.assertIsNone(b.advice("engine",None))
        facts=self.facts()
        facts["installation"]="failed"
        item=b.advice("engine",facts)
        self.assertIn("安装首败",item["next"])
        self.assertIn("缺模型",item["quality"])
        self.assertIn("80%",item["cost"])
        self.assertIn("按授权和预算带队",item["cost"])
        for key in ("unseen_quality","user_gain","same_scope_agreement","product_saving"):
            self.assertIsNone(facts[key])

    def test_research_brief_on_both_stages_and_cache_without_extra_writes(self):
        record(self.root/"target.json",{})
        review=fx.Observer()
        self.addCleanup(review.doCleanups)
        review.setUp()
        review.scope["roots"]={"review":fx.A}
        for role,observer in (("engine",self.fx),("review",review)):
            profile=self.profile if role=="engine" else dict(role=role,scope=observer.scope)
            folder=self.root/role
            record(folder/"local.json",profile)
            client=fx.Fake()
            view=observer.scan()
            with patch.object(progress,"Client",return_value=client),patch.object(b,"update",return_value=view), \
                    patch.object(b,"HERE",self.root/"versions"/REL),patch.object(b,"optional_reference",return_value=None):
                for stage in ("verified","cached"):
                    with redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(b.execute(self.root,"stage",role,"current",False),0)
                    result=audit.decode(out.getvalue())
                    self.assertEqual(result["status"],stage)
                    self.assert_research_brief(result["work"])
                    handover=audit.decode((folder/"handover.json").read_bytes())
                    self.assert_research_brief(handover["work"])
                    self.assertEqual(handover["status"],"hold")
                    self.assertEqual(client.writes,1)

    def test_cached_check_yields_local_work_without_changing_pins(self):
        self.build_trial()
        self.build_old()
        write(self.claim,self.entry)
        record(self.folder/"local.json",self.profile)
        item=dict(SYNC,base=REL,scope="preferences_only",program_status="unchanged")
        with patch.object(b.policy,"Reader") as get,patch.object(b,"HERE",self.root/"versions"/REL):
            get.return_value.inspect.return_value=item
            buf=io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(b.execute(self.root,"check","engine","unknown",False),0)
            out=audit.decode(buf.getvalue())
            self.assertEqual(audit.sync_pin(out,"engine","live"),audit.sync_pin(item,"engine","live"))
            self.assertNotIn("work",audit.decode((self.folder/"preferences.json").read_bytes()))
            self.assertIn("work",out)
            self.assertLess(len(buf.getvalue().encode()),1600)
            raw=dict(aggregated_output=buf.getvalue(),exit_code=0,cwd=self.root.as_uri(),
                     command="python -I -B -S -X utf8 guardian.py check --root . --role engine".split())
            with patch.object(native,"ROOT",self.root/"versions"/REL):
                native.sync_output(self.fx.db,fx.A,"engine",raw,100,"check1")
                native.observer_output(self.fx.db,fx.A,"engine",raw,100,"check2")
            kinds={r[0] for r in self.fx.db.execute("SELECT kind FROM marks WHERE ts=100")}
            self.assertTrue({"ready","observer_check","brief_check"}<=kinds)
            again=io.StringIO()
            with redirect_stdout(again):
                self.assertEqual(b.execute(self.root,"check","engine","unknown",False),0)
            repeat=audit.decode(again.getvalue())
            self.assertEqual(repeat["work"]["next"],out["work"]["next"])
            self.assertLess(len(again.getvalue()),len(buf.getvalue()))
            get.return_value.inspect.return_value=dict(item,status="unchanged")
            with redirect_stdout(io.StringIO()) as fresh:
                self.assertEqual(b.execute(self.root,"check","engine","unknown",False),0)
            self.assertEqual(audit.decode(fresh.getvalue())["work"],repeat["work"])
            write(self.claim,self.entry.replace(WHEEL,CASE))
            changed=io.StringIO()
            with redirect_stdout(changed):
                self.assertEqual(b.execute(self.root,"check","engine","unknown",False),0)
            after=audit.decode(changed.getvalue())
            self.assertNotEqual(after["work"]["pair"],out["work"]["pair"])
            self.assertEqual(after["work"]["quality"],out["work"]["quality"])
            get.return_value.inspect.return_value=dict(item,status="keep_previous")
            buf=io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(b.execute(self.root,"check","engine","unknown",False),1)
            self.assertNotIn("work",audit.decode(buf.getvalue()))

    def test_distinguish_program_run_from_brief_return(self):
        install=self.root/"tool"
        brief=b.advice("engine",self.facts())
        def event(sec,op,work):
            data=dict(SYNC,base=REL,scope="preferences_only") if op=="check" else dict(status="cached")
            out=json.dumps(dict(data,collector=REL,role="engine",work=work),ensure_ascii=False)
            cmd=f"python -I -B -S -X utf8 guardian.py {op} --root . --role engine"
            return fx.line("event_msg",sec,type="item_completed",thread_id=fx.A,item=dict(type="CommandExecution",
                    id="evt-"+str(sec),command=["pwsh.exe","-Command",cmd],exit_code=0,status="completed",
                    cwd=install.as_uri(),aggregated_output=out))
        def add(*events):
            with self.fx.a.open("ab") as f:
                f.write(b"".join(events))
            return progress.compact(self.fx.scan(),"engine",REL)["management"]
        with patch.object(native,"ROOT",install/"versions"/REL):
            bad=add(event(11,"check",dict(brief,other=fx.LEAK)),event(12,"stage",brief))
            self.assertIsNotNone(bad["role_use_pair"])
            self.assertIsNone(bad["brief_pair"])
            check=add(event(13,"check",brief))
            self.assertIsNotNone(check["brief_check_at"])
            self.assertIsNone(check["brief_pair"])
            both=add(event(14,"stage",brief))
            self.assertEqual(both["brief_pair"]["check"],check["brief_check_at"])
            self.assertIsNone(progress.compact(self.fx.scan(),"engine","9"*40)["management"]["brief_pair"])
            self.assertNotIn(fx.LEAK,json.dumps(both))

    def test_two_confirmed_stages_and_cached_replay(self):
        self.build_old()
        work,comparison={},{}
        view=self.fx.scan()
        data,opts=b.report(self.folder,view,"engine",REL,self.profile,"unknown",work,comparison)
        client=fx.Fake()
        record(self.root/"target.json",{})
        def send():
            with patch.object(progress,"Client",return_value=client),redirect_stdout(io.StringIO()) as out:
                b.deliver(self.root,self.folder,"engine",view,REL,data,opts,"unknown",work,comparison)
            return audit.decode(out.getvalue())
        self.assertEqual(send()["status"],"verified")
        p=self.folder/"delivery.json"
        receipt=p.read_bytes()
        self.assertEqual(audit.decode(receipt)["baseline"]["comparison"],comparison)
        self.assertEqual(send()["status"],"cached")
        self.assertEqual(receipt,p.read_bytes())
        self.assertEqual(client.writes,1)
        self.build_trial()
        data,opts=b.report(self.folder,view,"engine",REL,self.profile,"unknown",work,comparison)
        self.assertEqual(receipt,p.read_bytes())
        self.assertEqual(send()["status"],"verified")
        self.assertEqual(client.writes,2)
        self.assertTrue("work" in send())
        self.assertEqual(client.writes,2)


if __name__=="__main__":
    unittest.main()
