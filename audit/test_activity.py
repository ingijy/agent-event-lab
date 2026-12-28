"""Offline synthetic activity checks. All paths, flags and records below belong only to these fixtures."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import native
import progress as p
import test_observer as fx
import test_ideas as ideas


def event(tid,uid,kind="CommandExecution",**data):
    return fx.line("event_msg",9,type="item_completed",thread_id=tid,
                   item=dict(type=kind,id=uid,status="completed",**data))


class Activity(unittest.TestCase):
    def setUp(self):
        self.f=f=fx.Observer()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def test_classifier_only_first_invocation(self):
        ps=[r"X:\bin\pwsh.exe","-Command"]
        for argv,k in [(ps+["[Console]::OutputEncoding='utf8'; Get-Content private; python -m unittest"],"lookup"),
                       (["python","-I","-m","unittest","discover"],"test"),
                       (["python","-c","print('pytest')"],"script"),
                       (["python","--replay"],"replay"),(["python","-m","build"],"package"),
                       (ps+["git status"],"git"),(["pytest"],"test"),(["python","core.py"],"script"),
                       (ps+["Write-Host 'python -m pytest'"],"other"), ([], "other"),
                       (None,"other"),(["git",None],"other"),(["x"]*129,"other")]:
            self.assertEqual(native.operation_hint(argv),k)
        self.assertEqual(native.edit_hint({"check.md":{"type":"update","unified_diff":fx.LEAK}}),"docs:update")
        self.assertEqual(native.edit_hint({"a.py":{"type":"add"},"x.md":{"type":"update"}}),"mixed:mixed")
        for bad in ({},{str(n):{"type":"add"} for n in range(129)},{"a.py":None}):
            self.assertEqual(native.edit_hint(bad),"unknown:unknown")

    def test_metadata_only_and_repeated_scan(self):
        f=self.f
        f.scan()
        cmd=event(fx.A,"1",command=["git",fx.LEAK],aggregated_output=fx.LEAK,cwd=fx.LEAK,exit_code=1)
        changes={fx.LEAK+"/test_feature.py":dict(type="add",content=fx.LEAK)}
        edit=event(fx.A,"2","FileChange",changes=changes)
        with f.a.open("ab") as a:
            a.write(cmd*2+edit*2+event(fx.C,"bad",command=["pytest"]))
        with f.b.open("ab") as b:
            b.write(event(fx.B,"3",command=["python","-m","unittest",fx.LEAK]))
        native.mark(f.db,fx.A,"legacy","command",native.ms(fx.T0),1,json.dumps(["x","cmd",0,0,None]))
        f.db.commit()
        view=f.scan()
        work=p.compact(view,"engine",fx.READY)["work_record"]
        timeline=work["timeline"]
        self.assertEqual(timeline["active_windows"],1)
        lead=timeline["totals"]["lead"]
        child=timeline["totals"]["children"]
        self.assertEqual((lead["commands"],lead["cmd_git"],lead["cmd_unmarked"],lead["nonzero"]),(2,1,1,1))
        self.assertEqual((lead["calls"],lead["edits"],lead["fresh"],lead["output"]),(1,1,2,2))
        self.assertEqual((child["child_completed"],child["cmd_test"],child["exit_unknown"],child["calls"]),(1,1,1,1))
        self.assertEqual(work["activity"]["lead"]["hints"]["tests"]["add"],1)
        self.assertEqual(f.scan(),view)
        self.assertEqual(f.stats["bytes"],0)
        for raw in (fx.LEAK,"test_feature","unittest"):
            self.assertNotIn(raw,json.dumps(work))
            self.assertNotIn(raw,"\n".join(f.db.iterdump()))

    def test_window_bounds_and_output_allowlist(self):
        t=native.ms(fx.T0)
        cells=[(t+i*600000,"lead",dict(calls=1,commands=1,cmd_other=1,tip=fx.LEAK)) for i in range(17)]
        series=p.activity_timeline(cells[::-1])
        self.assertEqual((series["active_windows"],len(series["recent"])),(17,12))
        self.assertEqual(series["recent"][0]["start"],native.stamp(t+5*600000))
        self.assertEqual(series["totals"]["lead"]["calls"],17)
        self.assertNotIn(fx.LEAK,json.dumps(series))
        for invalid in ([cells[0]]*2,[(t,fx.LEAK,{})],[(t+1,"lead",{})],[(t,"lead",dict(calls=True))],
                        [(t,"lead",dict(cmd_test=1))],[(t,"lead",dict(commands=1,nonzero=1,exit_unknown=1))]):
            with self.assertRaises(ValueError):
                p.activity_timeline(invalid)

    def test_trim_oldest_preserve_counters_and_original_work(self):
        view=self.f.scan()
        lane=view["lanes"]["engine"]
        lane["activity_cells"]=[(native.ms(fx.T0)+i*600000,"lead",dict(calls=1,commands=3,cmd_git=2))
                                for i in range(20)]
        data=p.compact(view,"engine",fx.READY)
        timeline=data["work_record"]["timeline"]
        size=len((json.dumps(dict(data=data,sent_at="2000-01-01T00:00:00+00:00"),indent=2)+"\n").encode())
        with patch.object(p,"MAX_BYTES",size-1):
            smaller=p.compact(view,"engine",fx.READY)["work_record"]
        self.assertEqual(smaller["timeline"]["recent"],timeline["recent"][1:])
        self.assertEqual(smaller["timeline"]["totals"],timeline["totals"])
        self.assertEqual(smaller["activity"],data["work_record"]["activity"])

    def test_same_stdout_no_extra_request_and_cached_delivery_both_sides(self):
        obj=ideas.Ideas()
        self.addCleanup(obj.doCleanups)
        obj.setUp()
        (obj.root/"NO-REFERENCES").touch()
        for i,role in enumerate(("engine","review"),1):
            obj.c.reply=ideas.doc(role,1)
            first=obj.stage(role=role)
            self.assertEqual(first,dict(status="verified",program="unknown",role=role,collector=fx.READY,work=obj.work))
            self.assertEqual(obj.stage(role=role)["status"],"cached")
            self.assertEqual(obj.c.extra,[])
            self.assertEqual(obj.c.writes,i)
            self.assertFalse((obj.root/role/"ideas-check.json").exists())
            record=obj.c.get(role,p.BRANCH)[0]["data"]["work_record"]
            self.assertEqual(record["timeline"]["totals"]["lead"]["calls"],1)
            self.assertNotIn(fx.LEAK,json.dumps(record))
