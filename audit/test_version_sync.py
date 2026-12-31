"""Synthetic stage boundaries. No external requests or real project files."""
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
from test_ideas import Source,doc
from test_audit import SYNC


class Cloud(Source):
    def __init__(self):
        super().__init__()
        self.head=fx.READY
        self.index="7"*40
        self.probes=[]

    def call(self,path,body=None,*,timeout=12):
        if path.endswith("/git/ref/heads/coordination-observer"):
            self.probes.append((path,timeout))
            return dict(ref="refs/heads/coordination-observer",object=dict(type="commit",sha=self.head))
        if "/contents/management?ref=" in path:
            self.probes.append((path,timeout))
            return [dict(name=k,path="management/"+k,type="file",sha=self.index)
                    for k in ("README.md","METHOD.md",fx.LEAK)]
        return super().call(path,body,timeout=timeout)


class Versions(unittest.TestCase):
    def setUp(self):
        self.fx=fx.Observer()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.root=self.fx.root
        self.folder=self.root/"engine"
        self.folder.mkdir()
        native.save(self.root/"target.json",{})
        native.save(self.folder/"local.json",dict(role="engine",scope=dict(roots=dict(engine=fx.A))))
        self.c=Cloud()
        self.now=123456
        self.archive="1"*64
        self.sealed=True
        self.item=dict(SYNC,base=fx.READY,observed=fx.READY,status="unchanged",
                       program_status="unchanged",routine="balanced",scope="preferences_only")
        self.reader=self.enter_patch(b.policy,"Reader").return_value
        self.reader.inspect.return_value=self.item
        self.enter_patch(b,"HERE",self.root/"versions"/fx.READY)
        self.enter_patch(b,"product",side_effect=self.product)
        self.enter_patch(b,"evidence",return_value=None)
        self.enter_patch(b,"update",side_effect=lambda *_: self.fx.scan())
        self.enter_patch(progress,"Client",return_value=self.c)
        self.enter_patch(b.time,"time",side_effect=lambda: self.now)

    def enter_patch(self,obj,key,*args,**kwargs):
        p=patch.object(obj,key,*args,**kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def product(self,folder,role,profile,identity):
        identity.update(archive=self.archive,preflight=None)
        return dict(version="0.1.2.dev3",archive=self.archive[:16],rule=fx.READY if self.sealed else None,
                    sealed=fx.T0 if self.sealed else None,finished=None,delivered=None,direct_links=None,
                    result="incomplete" if self.sealed else "unbound",attempts=None,passed=None)

    def run_stage(self,action="stage"):
        buf=io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(b.execute(self.root,action,"engine","current",False),0)
        out=buf.getvalue()
        self.assertNotIn(fx.LEAK,out)
        self.assertNotIn("示例正文",out)
        self.assertLess(len(out),1600)
        return audit.decode(out)

    def test_fast_repack_including_same_prefix_and_cached_delivery(self):
        self.run_stage("preview")
        self.assertEqual(self.c.probes,[])
        self.sealed=False
        self.run_stage()
        self.assertEqual(self.c.probes,[])
        self.assertFalse(b.previous_cycle(self.folder))
        self.sealed=True
        self.now+=1
        self.c.reply=doc("engine",1,2)
        out=self.run_stage()
        self.assertEqual([x["n"] for x in out["optional_reference"]["items"]],[2])
        self.reader.inspect.assert_called_once_with(refresh=True,cache_failures=False)
        self.assertEqual(len(self.c.probes),2)
        self.assertTrue(self.c.probes[-1][0].endswith("?ref="+"d"*40))
        self.assertEqual([s[1] for s in self.c.probes],[2,2])
        self.run_stage()
        self.assertEqual(self.run_stage()["status"],"cached")
        self.assertEqual(len(self.c.probes),2)
        self.assertEqual(len(self.c.extra),2)
        data=self.c.get("engine",progress.BRANCH)[0]["data"]
        last=data["management"]["last_version_sync"]
        self.assertEqual((last["archive"],last["high"],last["documents"]),("1"*16,2,"checked"))
        self.assertNotIn(fx.LEAK,audit.canonical(data))
        self.assertNotIn("index",last)
        self.now+=1
        self.c.reply=doc("engine",1,2,3)
        self.archive="1"*63+"2"
        self.c.index="9"*40
        self.c.head="4"*40
        self.item.update(observed="6"*40,routine="economy",program_status="review_required")
        out=self.run_stage()
        self.assertEqual(out["status"],"cached")
        self.assertIn("管理索引变更",out["cloud"])
        self.assertIn("维护复核",out["cloud"])
        self.assertIn(b.policy.FOCUS["economy"],out["cloud"])
        self.assertEqual(out["optional_reference"]["items"][0]["n"],3)
        self.assertEqual(self.reader.inspect.call_count,2)
        self.assertFalse((self.folder/"preferences.json").exists())
        self.assertEqual(b.previous_cycle(self.folder)["archive"],self.archive)
        cmd="python -I -B -S -X utf8 guardian.py stage --root . --role engine"
        with patch.object(native,"ROOT",self.root/"versions"/fx.READY):
            with self.fx.a.open("ab") as f:
                f.write(fx.line("event_msg",8,type="item_completed",thread_id=fx.A,item=dict(
                        type="CommandExecution",id="rep",command=cmd.split(),exit_code=0,
                        cwd=self.root.as_uri(),aggregated_output=audit.canonical(out))))
            proof=progress.compact(self.fx.scan(),"engine",fx.READY)["management"]["reference_output"]
            self.assertEqual([r["n"] for r in proof],[3])

    def test_old_cursor_no_root_evidence_one_new_excerpt_only(self):
        # A previous receiver flushed a summary outside a recorded lead command.
        self.c.reply=doc("engine",3)
        self.c.reply["items"][0]["detail"]="新材料供独立判断。"*15
        native.save(self.folder/"ideas.json",self.c.reply)
        native.save(self.folder/"ideas-check.json",dict(role="engine",at=self.now,seen=3))
        native.save(self.folder/"local.json",dict(role="engine",scope=dict(roots=dict(engine=fx.A)),
                                                references_at_check=True))
        self.assertNotIn("optional_reference",self.run_stage())
        self.assertEqual(len(self.c.extra),1)
        paused=self.root/"NO-REFERENCES"
        paused.touch()
        self.assertNotIn("optional_reference",self.run_stage("check"))
        paused.unlink()
        with patch.object(b,"emit",side_effect=BrokenPipeError),self.assertRaises(BrokenPipeError):
            self.run_stage("check")
        self.assertEqual(b.reference_sync(self.folder,"engine")["flushed"],[])
        item=self.run_stage("check")["optional_reference"]["items"][0]
        self.assertEqual(item["n"],3)
        self.assertTrue(item["summary"].startswith("正文节选 新材料"))
        self.assertLessEqual(len(item["summary"]),72)
        self.assertNotIn("optional_reference",self.run_stage("check"))
        self.assertEqual(len(self.c.extra),1)
        self.assertEqual(b.reference_sync(self.folder,"engine")["flushed"],[3])
        self.archive="f"*64
        self.now+=901
        self.run_stage()
        self.assertNotIn("optional_reference",self.run_stage("check"))

    def test_errors_delay_only_the_same_build_and_export_no_text(self):
        self.reader.inspect.return_value=dict(self.item,status="keep_previous")
        self.c.reply=subprocess.TimeoutExpired("offline",2)
        self.c.index=fx.LEAK
        self.c.head=fx.LEAK
        self.assertEqual(self.run_stage()["status"],"verified")
        row=b.previous_cycle(self.folder)
        self.assertEqual([row[k] for k in ("rules","observer","documents","ideas")],[None,None,"failed","failed"])
        self.run_stage()
        self.assertEqual(len(self.c.probes),2)
        self.assertEqual(len(self.c.extra),1)
        self.now+=901
        self.c.reply=doc("engine",1)
        self.c.index=self.c.head=fx.READY
        self.reader.inspect.return_value=self.item
        self.assertIn("optional_reference",self.run_stage())
        self.assertEqual(len(self.c.probes),4)
        self.assertEqual(b.previous_cycle(self.folder)["ideas"],"checked")

    def test_disabled_pause_failed_write_and_broken_pipe(self):
        gate=self.root/"NO-REFERENCES"
        gate.touch()
        self.assertNotIn("optional_reference",self.run_stage())
        self.assertFalse(self.c.extra)
        self.assertEqual(b.previous_cycle(self.folder)["ideas"],"off")
        gate.unlink()
        with patch.object(b,"emit",side_effect=BrokenPipeError),self.assertRaises(BrokenPipeError):
            self.run_stage()
        self.assertEqual(b.reference_sync(self.folder,"engine")["seen"],0)
        self.assertEqual(b.previous_cycle(self.folder)["ideas"],"off")
        self.assertIn("optional_reference",self.run_stage())
        count=len(self.c.probes)
        self.archive="4"*64
        pause=self.root/"STOP-engine"
        pause.touch()
        with self.assertRaises(ValueError):
            self.run_stage()
        pause.unlink()
        self.c.conflict=True
        with self.assertRaises(ValueError):
            self.run_stage()
        self.assertEqual(len(self.c.probes),count)


if __name__=="__main__":
    unittest.main()
