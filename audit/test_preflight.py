"""Small fabricated Python package, receipts and stale example. No installation."""
import base64
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit
import boundary
import native
import progress
import test_work

VER="1.0.0.dev2"
WHL=f"demo-{VER}-py3-none-any.whl"
INFO=f"demo-{VER}.dist-info/"
LINKS=[dict(document="example.json",keys=["file","digest"],target="wheel:demo.py")]


def archive(files):
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w") as z:
        for k,v in files.items():
            z.writestr(k,v)
    return buf.getvalue()


def fixture(src=b"raise Exception('never import')",stale=False,wrong=False,bad_record=False,extra=None):
    wheel={"demo.py":src,INFO+"METADATA":b"Version: "+(b"old" if wrong else VER.encode())+b"\n"}
    index=INFO+"RECORD"
    def digest(v):
        return base64.urlsafe_b64encode(hashlib.sha256(v).digest()).decode().rstrip("=")
    wheel[index]="".join(f"{k},sha256={digest(v)},{len(v)}\n" for k,v in wheel.items())+index+",,\n"
    if bad_record:
        wheel["demo.py"]=b"pass"
    whl=archive(wheel)
    doc=dict(file=dict(digest=hashlib.sha256(b"old" if stale else src).hexdigest()))
    return archive({WHL:whl,"example.json":audit.canonical(doc),**(extra or {})}),hashlib.sha256(whl).hexdigest()


class Gate(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name).resolve()
        self.zip=root/f"sample-{VER}.zip"
        self.bind=root/"pin"
        folder=root/"engine"
        folder.mkdir()
        self.profile=folder/"local.json"
        self.layout=dict(pattern=r"sample-(?P<version>1\.0\.0\.dev(?P<n>\d+))\.zip",
                         bind="pin",result="{slot}",log="{slot}.log")
        native.save(self.profile,dict(bundle=str(root),layout=self.layout,role="engine",
                                     scope=dict(roots={"engine":"x"}),preflight_links=LINKS))

    def make(self,**opts):
        data,whl=fixture(**opts)
        self.zip.write_bytes(data)
        digest=progress.sha(self.zip)
        native.save(self.bind,dict(archive=digest,at="2020-01-01T00:00:00Z",rules=dict(role="engine",ready="a"*40),wheel=whl))
        return dict(archive=digest,candidate=self.zip,binding=self.bind)

    def cli(self,*args):
        p=subprocess.run([sys.executable,"-I","-B","-S","-X","utf8",progress.__file__,*args],
                         capture_output=True,timeout=10)
        self.assertIn(p.returncode,(0,1))
        self.assertFalse(p.stderr)
        return p.returncode,audit.decode(p.stdout)

    def test_nonzero_stops_before_install(self):
        args=["preflight",self.zip,"--profile",self.profile]
        self.make(stale=True)
        self.assertEqual(self.cli(*args),(1,dict(preflight="hold_links")))
        self.make()
        self.assertEqual(self.cli(*args),(0,dict(preflight="passed")))
        self.zip.write_bytes(b"changed")
        self.assertEqual(self.cli(*args),(1,dict(preflight="hold_binding")))
        path=self.zip.with_suffix(".py")
        path.write_bytes(b"raise Exception()")
        self.assertEqual(self.cli("source",path),(0,dict(source="passed")))
        path.write_bytes(b"break")
        self.assertEqual(self.cli("source",path),(1,dict(source="hold_python")))

    def test_proof_requires_command_before_both_bound_installations(self):
        root,folder=self.zip.parent,self.profile.parent
        ident=self.make()
        def check():
            fresh=dict(preflight="passed")
            product=progress.evidence(root,self.layout,self.zip,identity=fresh)
            return progress.before_install(folder,fresh,product,LINKS)
        self.assertIsNone(check())
        args=["preflight",self.zip,"--profile",self.profile]
        (root/"STOP-engine").touch()
        self.assertEqual(self.cli(*args)[0],1)
        (root/"STOP-engine").unlink()
        self.assertEqual(self.cli(*args)[0],0)
        self.assertIsNone(check())
        for slot in "ab":
            log=root/(slot+".log")
            log.write_bytes(b"test")
            at="2090-01-01T00:00:00Z"
            native.save(root/slot,dict(archive=ident["archive"],slot=slot,started=at,finished=at,
                                       code=0,log=progress.sha(log)))
        self.assertIs(check(),True)
        (folder/"preflight-proof.json").unlink()
        self.assertEqual(self.cli(*args)[0],0)
        self.assertIsNone(check())

    def test_version_record_and_mapping(self):
        for kw,reason in ((dict(wrong=True),"wheel"),(dict(bad_record=True),"wheel"),
                          (dict(extra={"../other":b"x"}),"archive"),(dict(src=b"x ="),"python"),
                          (dict(extra={"bad.py":b"if"}),"python"),(dict(stale=True),"links")):
            self.assertEqual(progress.inspect_package(self.make(**kw),VER,LINKS),"hold_"+reason)
        for bad in (None,[],[dict(LINKS[0],keys=["other"])],[dict(LINKS[0],target="../demo.py")]):
            self.assertEqual(progress.inspect_package(self.make(),VER,bad),"hold_links")

    def test_repeated_observation_and_new_archive(self):
        cache=self.zip.parent/"cache"
        ok=self.make()
        self.assertEqual(progress.inspect_package(ok,VER,LINKS,cache),"passed")
        with patch.object(progress,"members",side_effect=AssertionError) as read:
            self.assertEqual(progress.inspect_package(ok,VER,LINKS,cache),"passed")
            read.assert_not_called()
        self.assertEqual(progress.inspect_package(self.make(stale=True),VER,LINKS,cache),"hold_links")

    def test_live_boundary_holds_but_preserves_delivery(self):
        work=test_work.Work()
        self.addCleanup(work.doCleanups)
        work.setUp()
        work.profile["preflight_links"]=LINKS
        work.profile["references_at_check"]=True
        data,_=boundary.report(work.folder,work.fx.scan(),"engine",test_work.REL,work.profile,"unknown")
        self.assertEqual(data["management"]["preflight"],"hold_archive")
        self.assertEqual(data["management"]["references"],"check_stage")
        self.assertEqual(data["product"]["passed"],2)
        self.assertNotIn("example.json",audit.canonical(data))
        state=audit.decode((work.folder/"handover.json").read_bytes())
        self.assertIn("送评待核",state["work"]["pair"])
        (work.root/"NO-REFERENCES").touch()
        data,_=boundary.report(work.folder,work.fx.scan(),"engine",test_work.REL,work.profile,"unknown")
        self.assertEqual(data["management"]["references"],"off")
        self.assertIsNone(boundary.product(work.folder,"review",work.profile,{}))

    def test_wait_and_claim_are_different(self):
        for state,expected in (("no_open",True),("claimed",False),("submitted",False),("verify",False)):
            out=boundary.advice("review",dict(exchange=state,interval=None))
            self.assertEqual("公开样本" in out["next"],expected)
            self.assertTrue(native.has_work(dict(work=out)))


if __name__=="__main__":
    unittest.main()
