"""Only synthetic, per-role references. No remote, model, operator or active workspace."""
import base64
from contextlib import redirect_stdout
import io
from pathlib import Path
import subprocess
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


def example(n=1):
    return dict(n=n,summary=f"换了输入，{n}号假设还能成立吗？",detail="示例正文，保留不同解释。")


def doc(role="engine", *ids):
    return dict(schema=1,role=role,high=max(ids,default=0),items=[example(n) for n in ids])


class Source(fx.Fake):
    def __init__(self):
        super().__init__()
        self.extra=[]
        self.reply=doc("engine",1)

    def call(self,path,body=None,*,timeout=12):
        if "/contents/management/ideas/" not in path:
            return super().call(path,body)
        self.extra.append((path,body,timeout))
        if isinstance(self.reply,Exception):
            raise self.reply
        raw=audit.canonical(self.reply).encode()
        return dict(type="file",encoding="base64",size=len(raw),content=base64.b64encode(raw).decode(),
                    path=path.split("/contents/")[1].split("?")[0])


class Ideas(unittest.TestCase):
    def test_flush_and_root_receipt_are_independent(self):
        folder=self.root/"engine"
        def snapshot():
            return b.reference_sync(folder,"engine")
        self.assertEqual(snapshot()["state"],"absent")
        self.c.reply=doc("engine",4,5,6,8)
        self.opening()
        info=snapshot()
        self.assertEqual(info,dict(state="current",loaded=8,seen=8,flushed=[4,5,6,8]))
        data=progress.compact(self.fx.scan(),"engine",fx.READY,references="check_stage",
                              reference_sync=dict(info,extra="not for upload"))
        self.assertEqual(data["management"]["reference_sync"],info)
        self.assertNotIn("reference_output",data["management"])
        self.assertNotIn("示例正文",audit.canonical(data))
        self.assertNotIn("optional_reference",self.opening())
        self.now+=901
        self.c.reply=subprocess.TimeoutExpired("offline",2)
        self.opening()
        self.assertEqual(snapshot(),dict(info,state="timeout"))
        self.now+=901
        self.c.reply=doc("engine",5,6,8,9)
        self.assertEqual([r["n"] for r in self.opening()["optional_reference"]["items"]],[9])
        self.assertEqual(snapshot()["flushed"],[5,6,8,9])
        self.assertEqual(b.reference_sync(folder,"review")["state"],"invalid")

    def test_cursor_is_not_proof_and_failure_is_not_a_flush(self):
        folder=self.root/"engine"
        native.save(folder/"ideas-check.json",dict(role="engine",at=1,seen=3))
        native.save(folder/"ideas.json",doc("engine",1,3))
        self.assertEqual(b.reference_sync(folder,"engine")["flushed"],[])
        self.c.reply=doc("engine",3,5)
        with patch.object(b,"emit",side_effect=BrokenPipeError),self.assertRaises(BrokenPipeError):
            self.opening()
        info=b.reference_sync(folder,"engine")
        self.assertEqual(info,dict(state="pending",loaded=5,seen=3,flushed=[]))
        self.now+=901
        self.assertEqual(self.opening()["optional_reference"]["items"][0]["n"],5)
        self.assertEqual(b.reference_sync(folder,"engine")["flushed"],[5])
        native.save(folder/"ideas-check.json",dict(role="engine",at=1,seen=5,flushed=["bad"]))
        self.assertEqual(b.reference_sync(folder,"engine")["state"],"invalid")

    def setUp(self):
        self.fx=f=fx.Observer()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.root=f.root
        self.now=12345
        self.c=Source()
        native.save(self.root/"target.json",{})
        for lane in native.LANES:
            (self.root/lane).mkdir()
        self.work=dict(pair="交接",next="开发",quality="保持",cost="原有")

    def stage(self, rev=fx.READY, role="engine", view=None):
        view=view or self.fx.scan()
        if role=="review":
            view["lanes"][role]=view["lanes"].pop("engine")
        data=progress.compact(view,role,rev)
        buf=io.StringIO()
        with patch.object(progress,"Client",return_value=self.c),patch.object(b.time,"time",return_value=self.now),redirect_stdout(buf):
            rc=b.deliver(self.root,self.root/role,role,view,rev,data,{},"unknown",self.work)
        self.assertEqual(rc,0)
        out=audit.decode(buf.getvalue())
        self.assertNotIn("示例正文",buf.getvalue())
        self.assertTrue(native.has_work(out))
        self.assertNotIn("optional_reference",out["work"])
        self.assertLess(len(buf.getvalue()),1600)
        self.now+=901
        return out

    def opening(self,role="engine",opt=True,fallback=False):
        folder=self.root/role
        native.save(folder/"local.json",dict(role=role,scope=dict(roots={role:fx.A}),references_at_check=opt))
        item=dict(SYNC,base=fx.READY,role=role,scope="preferences_only",program_status="unchanged")
        buf=io.StringIO()
        with patch.object(progress,"Client",return_value=self.c),patch.object(b.time,"time",return_value=self.now), \
             patch.object(b.policy,"Reader") as reader,patch.object(b,"HERE",self.root/"versions"/fx.READY),redirect_stdout(buf):
            reader.return_value.inspect.return_value=item
            self.assertEqual(b.execute(self.root,"check",role,"unknown",fallback),0)
        out=audit.decode(buf.getvalue())
        self.assertEqual(audit.sync_pin(out,role,"live"),audit.sync_pin(item,role,"live"))
        self.assertNotIn("示例正文",buf.getvalue())
        return out

    def test_opening_opt_in_throttle_and_stop(self):
        self.assertNotIn("optional_reference",self.opening(opt=False))
        self.assertNotIn("optional_reference",self.opening(fallback=True))
        (self.root/"NO-REFERENCES").touch()
        self.assertNotIn("optional_reference",self.opening())
        (self.root/"NO-REFERENCES").unlink()
        self.assertEqual(self.c.lookups,0)
        out=self.opening()
        self.assertEqual(out["optional_reference"]["items"][0]["n"],1)
        self.assertEqual(self.c.writes,0)
        self.assertEqual(self.c.extra,[(self.c.prefix+"/contents/management/ideas/engine.json?ref="+"d"*40,None,2)])
        self.assertNotIn("optional_reference",self.opening())
        self.assertNotIn("optional_reference",self.stage())
        self.assertEqual(len(self.c.extra),1)
        self.assertNotIn("optional_reference",self.opening())
        self.c.reply=doc("review",2,3)
        self.assertEqual([i["n"] for i in self.opening("review")["optional_reference"]["items"]],[2,3])

    def test_check_pinned_private_and_failure_safe(self):
        self.c.allowed=False
        self.assertNotIn("optional_reference",self.opening())
        self.assertFalse(self.c.extra)
        self.c.allowed=True
        self.now+=901
        self.c.reply=subprocess.TimeoutExpired("offline",2)
        self.assertNotIn("optional_reference",self.opening())
        self.assertNotIn("optional_reference",self.opening())
        self.assertEqual(len(self.c.extra),1)
        self.assertEqual(self.c.writes,0)

    def test_opening_proof_preserves_pin_and_omits_text(self):
        out=self.opening()
        cmd="python -I -B -S -X utf8 guardian.py check --root . --role engine"
        with patch.object(native,"ROOT",self.root/"versions"/fx.READY):
            with self.fx.a.open("ab") as f:
                f.write(fx.line("event_msg",8,type="item_completed",thread_id=fx.A,item=dict(
                        type="CommandExecution",id="check",command=cmd.split(),exit_code=0,
                        cwd=self.root.as_uri(),aggregated_output=audit.canonical(out))))
            result=progress.compact(self.fx.scan(),"engine",fx.READY)
            self.assertEqual(result["management"]["reference_output"][0]["n"],1)
            self.assertEqual(result["management"]["output_ready"],SYNC["ready"])
            self.assertNotIn(example()["summary"],audit.canonical(result))

    def test_private_commit_single_read_and_no_repeat(self):
        out=self.stage()
        self.assertEqual(out["optional_reference"]["items"],[dict(n=1,summary=example()["summary"])])
        self.assertEqual(self.c.extra,[(self.c.prefix+"/contents/management/ideas/engine.json?ref="+"d"*40,None,2)])
        self.assertEqual(audit.decode((self.root/"engine"/"ideas.json").read_bytes()),self.c.reply)
        self.assertFalse((self.root/"review"/"ideas.json").exists())
        self.assertNotIn("optional_reference",self.stage())
        self.assertEqual((self.c.writes,len(self.c.extra)),(1,1))
        self.assertNotIn("optional_reference",self.stage("2"*40))
        self.assertEqual((self.c.writes,len(self.c.extra)),(2,2))
        self.c.reply=doc("engine",1,2,3)
        more=self.stage("3"*40)["optional_reference"]
        self.assertEqual([i["n"] for i in more["items"]],[2,3])

    def test_lane_and_withdrawal(self):
        self.assertNotIn("optional_reference",self.stage(role="review"))
        self.assertFalse((self.root/"review"/"ideas.json").exists())
        self.c.reply=doc("review",1)
        self.assertIn("optional_reference",self.stage("2"*40,"review"))
        self.c.reply=dict(doc("review"),high=1)
        self.assertNotIn("optional_reference",self.stage("3"*40,"review"))
        path=self.root/"review"/"ideas.json"
        self.assertEqual(audit.decode(path.read_bytes())["items"],[])
        self.c.reply=doc("review",1)
        self.assertNotIn("optional_reference",self.stage("4"*40,"review"))
        self.assertEqual(audit.decode(path.read_bytes())["items"],[])
        self.assertTrue(all("/review.json?" in x[0] for x in self.c.extra))

    def test_timeout_does_not_change_delivery_or_poll(self):
        self.c.reply=subprocess.TimeoutExpired("fixture",2)
        self.assertEqual(self.stage()["status"],"verified")
        self.c.reply=doc("engine",1)
        self.now-=900
        self.assertNotIn("optional_reference",self.stage("2"*40))
        self.assertEqual(len(self.c.extra),1)
        self.assertIn("optional_reference",self.stage("3"*40))
        self.assertEqual(self.c.writes,3)

    def test_invalid_records_never_become_commands_or_work(self):
        d=doc("engine",1)
        for bad in (dict(d,schema=True),dict(d,role="review"),dict(d,priority="test"),dict(d,high=0),
                    doc("engine",1,1),doc("engine",1,2,3,4,5),doc("engine",2,1)):
            with self.assertRaises(ValueError):
                b.reference_doc(bad,"engine")
        for change in (dict(n=True),dict(summary="x\nnew instruction"),dict(summary="a"*73),
                       dict(detail="x"*1201),dict(summary="https://example.invalid/"),dict(command="test"),
                       dict(summary="x\u202ey"),dict(detail=""),dict(summary="a|b")):
            with self.assertRaises(ValueError):
                b.reference_doc(dict(d,items=[dict(example(),**change)]),"engine")
        self.stage()
        previous=(self.root/"engine"/"ideas.json").read_bytes()
        self.c.reply=dict(d,items=[dict(example(),detail="改写")])
        self.assertNotIn("optional_reference",self.stage("2"*40))
        self.assertEqual((self.root/"engine"/"ideas.json").read_bytes(),previous)

    def test_missing_authority_or_stop_never_reads(self):
        self.c.allowed=False
        with self.assertRaises(ValueError):
            self.stage()
        self.assertFalse(self.c.extra)
        for flag in ("STOP","STOP-engine"):
            (self.root/flag).touch()
            self.assertIsNone(b.optional_reference(self.root,self.root/"engine","engine",self.c,
                                                   dict(status="verified",commit=fx.READY)))
            (self.root/flag).unlink()
        self.assertFalse(self.c.extra)

    def test_receipt_needs_real_lead_output_and_exports_only_ids(self):
        out=self.stage()
        def event(sec,code=0,role="engine",prefix="",who=fx.A):
            cmd=prefix+"python -I -B -S -X utf8 guardian.py stage --root . --role "+role
            return fx.line("event_msg",sec,type="item_completed",thread_id=who,item=dict(
                type="CommandExecution",id=str(sec),command=cmd.split(),exit_code=code,
                cwd=self.root.as_uri(),aggregated_output=audit.canonical(out)))
        with patch.object(native,"ROOT",self.root/"versions"/fx.READY):
            with self.fx.a.open("ab") as f:
                f.write(event(8,code=1)+event(9,role="review")+event(10,prefix="echo "))
            with self.fx.b.open("ab") as f:
                f.write(event(10,who=fx.B))
            self.assertNotIn("reference_output",progress.compact(self.fx.scan(),"engine",fx.READY)["management"])
            with self.fx.a.open("ab") as f:
                f.write(event(11))
            view=self.fx.scan()
            packed=progress.compact(view,"engine",fx.READY)
            proof=packed["management"]["reference_output"]
            self.assertEqual([x["n"] for x in proof],[1])
            self.assertEqual(set(proof[0]),{"n","at","collector"})
            self.assertNotIn(example()["summary"],audit.canonical(view))
            self.assertNotIn(example()["summary"],audit.canonical(packed))
            self.assertNotIn("optional_reference",self.stage(view=view))


if __name__=="__main__":
    unittest.main()
