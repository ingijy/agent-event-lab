"""Run the real command against temporary, invented role files and hook inputs."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

class Restore(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for name in ("restore.py","restore.core.json"):
            (self.root/name).write_bytes(Path(__file__).with_name(name).read_bytes())
        self.ids = {"engine":"a"*8+"-1111-2222-3333-"+"1"*12,"review":"b"*8+"-1111-2222-3333-"+"2"*12}
        for role,sid in self.ids.items():
            folder = self.root/role
            folder.mkdir()
            (folder/"local.json").write_text(json.dumps(dict(role=role,scope=dict(roots={role:sid}))))
            (folder/"ideas.json").write_text("NEVER_INJECT")

    def invoke(self,role="engine",**fields):
        event=dict(hook_event_name="SessionStart",source="compact",session_id=self.ids[role])
        event.update(fields)
        cmd=[sys.executable,"-I","-B","-S","-X","utf8",str(self.root/"restore.py"),
             str(self.root),role,self.ids[role]]
        p=subprocess.run(cmd,input=json.dumps(event).encode(),capture_output=True,timeout=5,check=True)
        self.assertFalse(p.stderr)
        result=json.loads(p.stdout)
        if not result:
            return ""
        out=result["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"],"SessionStart")
        msg=out["additionalContext"]
        self.assertNotIn("NEVER_INJECT",msg)
        self.assertLess(len(msg),550)
        return msg

    def test_roles_and_stop(self):
        review,engine=self.invoke("review"),self.invoke()
        self.assertIn("独立评测",review)
        self.assertNotIn("工程总控",review)
        self.assertIn("工程总控",engine)
        self.assertIn("核心研发",engine)
        self.assertIn("反例",review)
        self.assertIn("保留、简化或重做",engine)
        self.assertIn("简单方案",review)
        for msg in (engine,review):
            self.assertIn("试用",msg)
            self.assertIn("自主",msg)
            self.assertIn("备选理由",msg)
            self.assertIn("并行派工",msg)
            self.assertIn("先核暂停",msg)
        for args in [dict(source="resume"),dict(agent_id="child"),dict(session_id=self.ids["review"]),
                     dict(hook_event_name="PostCompact")]:
            self.assertFalse(self.invoke(**args))
        (self.root/"STOP-engine").touch()
        self.assertFalse(self.invoke())
        self.assertTrue(self.invoke("review"))
        (self.root/"STOP").touch()
        self.assertFalse(self.invoke("review"))

    def test_output_receipt_only_for_bound_role_when_enabled(self):
        f=self.root/"engine"/"local.json"
        receipt=f.with_name("restore-last.json")
        self.invoke()
        self.assertFalse(receipt.exists())
        f.write_text(json.dumps(dict(json.loads(f.read_bytes()),restore_receipt=True)))
        self.invoke(agent_id="child")
        self.assertFalse(receipt.exists())
        self.invoke()
        row=json.loads(receipt.read_bytes())
        self.assertEqual(set(row),{"core","at","role"})
        self.assertEqual(row["role"],"engine")
        self.assertEqual(len(row["core"]),64)
        self.assertFalse((self.root/"review"/receipt.name).exists())

    def test_research_choices_survive_compaction_without_overriding_limits(self):
        for role in self.ids:
            msg=self.invoke(role)
            for term in ("遇瓶颈可","不同原理","低成本","推翻假设","增减投入","放弃路线",
                         "自主","预算","旧票","同模型同流","80%","失败分析","双平台"):
                self.assertIn(term,msg)

    def test_fresh_each_time(self):
        p=self.root/"engine"/"preferences.json"
        for x,value in [("1","integration"),("2","user_impact"),("3","NEVER_INJECT")]:
            p.write_text(json.dumps(dict(role="engine",ready=x*40,status="cached",
                options=dict(report="brief",priority=value,reasoning="by_risk"))))
            msg=self.invoke()
            if x=="3":
                self.assertIn("偏好待核",msg)
            else:
                self.assertIn(value,msg)
                self.assertIn(x*8,msg)
            if x!="1":
                self.assertNotIn("integration",msg)

    def test_replace_core(self):
        self.assertIn("急事",self.invoke())
        p=self.root/"restore.core.json"
        replacement=p.with_suffix(".new")
        replacement.write_text(json.dumps(dict(common="新目标",engine="新工程",review="新评测")))
        replacement.replace(p)
        msg=self.invoke()
        self.assertIn("新目标新工程",msg)
        self.assertNotIn("急事",msg)
        self.assertNotIn("新评测",msg)
