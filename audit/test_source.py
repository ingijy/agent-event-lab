"""Native Git object stores with a local adapter for the documented GitHub operations."""
import json
import os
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
import select_source
import test_observer as fx


class Objects:
    def __init__(self,path):
        self.path=path
        self.git("init","--bare","-b","main",str(path))
        self.calls=[]
        self.fail=None
        self.visible=False

    def git(self,*args,data=None):
        return subprocess.run(["git","--git-dir",str(self.path),*args],input=data,
              env=dict(os.environ,GIT_INDEX_FILE=str(self.path/"scratch-index"),
              GIT_AUTHOR_NAME="test",GIT_AUTHOR_EMAIL="test@example.invalid",
              GIT_COMMITTER_NAME="test",GIT_COMMITTER_EMAIL="test@example.invalid"),
              capture_output=True,check=True).stdout.decode().strip()

    def set_main(self):
        tree=self.put_tree([dict(path="README.md",mode="100644",content="keep")])
        c=self.git("commit-tree",tree,"-m","base")
        self.git("update-ref","refs/heads/main",c)
        return c

    def put_tree(self,entries,base=None):
        self.git("read-tree",base or "--empty")
        for e in entries:
            if e["mode"]=="040000":
                if base:
                    self.git("read-tree","--empty")
                    for row in self.git("ls-tree","-r",base).splitlines():
                        mode,_,sha,name=row.split(None,3)
                        if not name.startswith(e["path"]+"/"):
                            self.git("update-index","--add","--cacheinfo",mode,sha,name)
                self.git("read-tree","-i","--prefix="+e["path"]+"/",e["sha"])
            else:
                sha=e.get("sha") or self.git("hash-object","-w","--stdin",data=e["content"].encode())
                self.git("update-index","--add","--cacheinfo",e["mode"],sha,e["path"])
        return self.git("write-tree")

    def call(self,client,path="",body=None,method="GET"):
        import base64
        client.active()
        self.calls.append((path,method))
        if not path:
            private=not client.public and not self.visible
            return dict(id=int(client.ident),full_name=client.repo,fork=False,archived=False,private=private,
                        visibility="private" if private else "public")
        if path.startswith("/git/ref/heads/"):
            ref="refs/heads/"+path.split("/heads/")[1]
            try:
                oid=self.git("rev-parse","--verify",ref)
            except subprocess.CalledProcessError:
                return None
            return dict(ref=ref,object=dict(type="commit",sha=oid))
        if path=="/git/trees":
            return dict(sha=self.put_tree(body["tree"],body.get("base_tree")))
        if path=="/git/blobs":
            return dict(sha=self.git("hash-object","-w","--stdin",data=base64.b64decode(body["content"])))
        if path.startswith("/git/trees/"):
            rev=path.split("/")[-1].split("?")[0]
            full=["-r"] if "?" in path else []
            entries=[]
            for line in self.git("-c","core.quotePath=false","ls-tree",*full,rev).splitlines():
                mode,kind,sha,name=line.split(None,3)
                entries.append(dict(path=name,mode=mode,type=kind,sha=sha))
            return dict(tree=entries,sha=self.git("rev-parse",rev+"^{tree}"),truncated=False)
        if path=="/git/commits":
            parents=sum((["-p",s] for s in body["parents"]),[])
            return dict(sha=self.git("commit-tree",body["tree"],*parents,"-m",body["message"]))
        if path.startswith("/git/commits/"):
            return dict(tree=dict(sha=self.git("rev-parse",path.split("/")[-1]+"^{tree}")))
        if path.startswith("/git/refs"):
            ref=body["ref"] if method=="POST" else path[5:]
            old="0"*40
            if method=="PATCH":
                if body["force"] is not False:
                    raise AssertionError()
                old=self.git("rev-parse",body["sha"]+"^")
            if self.fail=="conflict":
                raise ValueError("moved")
            self.git("update-ref",ref,body["sha"],old)
            if self.fail=="lost_ack":
                raise OSError("offline")
            return {}
        raise AssertionError(path)


class Sources(unittest.TestCase):
    def setUp(self):
        self.fx=f=fx.Observer()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.root=f.root
        self.private=Objects(f.root/"local.git")
        self.public=Objects(f.root/"remote.git")
        self.old=self.public.set_main()
        self.cfg=dict(role="engine",scope=f.scope,source_archive=dict(name="ingijy/demo",id="123"),publish_results=True)
        self.folder=f.root/"engine"
        self.pick=self.folder/"selected"
        self.pick.mkdir(parents=True)
        native.save(self.folder/"local.json",self.cfg)
        self.name="code.py"
        (self.pick/self.name).write_bytes(b"x=1\n")
        (self.pick/"result.csv").write_bytes(b"test,1\n")
        self.package=dict(version="0.4.0.dev1",result="checks_passed",direct_links=2,delivered=fx.T0,archive="a"*16)
        self.identity=dict(archive="a"*64,preflight="passed")
        def invoke(c,*args,**kw):
            return (self.public if c.public else self.private).call(c,*args,**kw)
        mock=patch.object(b.SourceRemote,"request",invoke)
        mock.start()
        self.addCleanup(mock.stop)

    def choose(self,publish=False):
        rel=None
        if publish:
            rel=dict(approved=True,version=self.package["version"],archive="a"*64,
                files={"result.csv":b.digest((self.pick/"result.csv").read_bytes())})
        select_source.choose(self.folder,"engine",[self.name,"result.csv"],release=rel)

    def send(self,before=True):
        return b.transfer_selection(self.folder,"engine",self.cfg,self.package,self.identity,before)

    def test_stage_only_and_private_receipt(self):
        self.choose()
        def report(stage):
            return b.report(self.folder,self.fx.scan(),"engine",fx.READY,self.cfg,"unknown",stage=stage)[0]["management"]
        self.assertNotIn("sources",report(False))
        self.assertFalse(self.private.calls)
        doc=report(True)["sources"]
        self.assertEqual(doc["private"],"verified")
        self.assertNotIn(self.name,json.dumps(doc))
        self.assertFalse(self.public.calls)
        self.assertEqual(self.private.git("show",doc["commit"]+":files/code.py"),"x=1")
        self.private.calls.clear()
        self.assertEqual(report(True)["sources"],doc)
        self.assertFalse(self.private.calls)
        (self.pick/self.name).write_bytes(b"x=2\n")
        self.choose()
        next_doc=report(True)["sources"]
        self.assertEqual(self.private.git("rev-parse",next_doc["commit"]+"^"),doc["commit"])
        self.assertEqual(self.private.git("show",next_doc["commit"]+":files/code.py"),"x=2")

    def test_decline_pause_mismatch_and_link(self):
        self.assertIsNone(self.send())
        select_source.choose(self.folder,"engine",[])
        self.assertIsNone(self.send())
        self.choose()
        stop=self.root/"STOP-engine"
        stop.touch()
        self.assertEqual(self.send()["private"],"held")
        stop.unlink()
        (self.pick/self.name).write_text("changed")
        self.assertEqual(self.send()["private"],"held")
        self.assertFalse(self.private.calls)
        for name in ("../outside.py",".github/workflows/x.yml","keys.pem","a/holdout/results.csv","blind/file.txt"):
            with self.assertRaises(ValueError): b.selection_name(name)
        with self.assertRaises(ValueError): b.inspect_selected("x.py",b"password='example_fixture'")
        data=audit.decode((self.folder/"selection.json").read_bytes())
        with self.assertRaises(ValueError):
            b.selected_files(self.folder,dict(data,files={"../file.py":"a"*64}))

    def test_wrong_visibility_and_conflict(self):
        self.choose(True)
        self.private.visible=True
        self.assertEqual(self.send()["private"],"held")
        self.assertTrue(all(m=="GET" for _,m in self.private.calls))
        self.private.visible=False
        self.private.fail="conflict"
        with patch.object(b.time,"time",return_value=2200000000):
            self.assertEqual(self.send()["private"],"held")
        self.assertFalse(self.public.calls)

    def test_recover_lost_ack_without_duplicate_commit(self):
        self.choose()
        self.private.fail="lost_ack"
        self.assertEqual(self.send()["private"],"held")
        tip=self.private.git("rev-parse","source/engine")
        self.private.fail=None
        self.private.calls.clear()
        self.assertEqual(self.send()["private"],"held")
        self.assertFalse(self.private.calls)
        with patch.object(b.time,"time",return_value=2200000000):
            self.assertEqual(self.send()["commit"],tip)
        self.assertTrue(all(m=="GET" for _,m in self.private.calls))

    def test_gate_and_publish_only_explicit_subset(self):
        self.choose(True)
        doc=self.send(False)
        self.assertEqual((doc["private"],doc["public"]),("verified","held"))
        self.assertFalse(self.public.calls)
        doc=self.send()
        self.assertEqual(doc["public"],"verified")
        self.assertEqual(self.public.git("rev-parse","main^"),self.old)
        self.assertEqual(self.public.git("ls-tree","-r","--name-only","main").splitlines(),
                         ["README.md","deliverables/0.4.0.dev1/result.csv"])
        self.assertEqual(self.public.git("show","main:README.md"),"keep")
        self.assertEqual(self.public.git("show","main:deliverables/0.4.0.dev1/result.csv"),"test,1")
        self.private.calls.clear()
        self.public.calls.clear()
        self.identity["archive"]="b"*64
        self.assertEqual(self.send(),doc)
        self.assertFalse(self.public.calls or self.private.calls)
        self.identity["archive"]="a"*64
        (self.pick/"result.csv").write_text("test,2")
        self.choose(True)
        self.assertEqual(self.send()["public"],"held")
        self.assertEqual(self.public.git("rev-parse","main"),doc["published"])

    def test_review_tooling_can_be_saved_but_not_publicly_released(self):
        folder=self.root/"review"
        (folder/"selected").mkdir(parents=True)
        cfg=dict(self.cfg,role="review",scope=dict(roots={"review":fx.B}))
        native.save(folder/"local.json",cfg)
        (folder/"selected"/"scorer.py").write_bytes(b"x=0")
        select_source.choose(folder,"review",["scorer.py"])
        out=b.transfer_selection(folder,"review",cfg,None,{},None)
        self.assertEqual(self.private.git("show","source/review:files/scorer.py"),"x=0")
        self.assertEqual(out["private"],"verified")
        self.assertFalse(self.public.calls)
        with self.assertRaises(ValueError):
            select_source.choose(folder,"review",["scorer.py"],release={"approved":True})
        self.assertFalse(self.public.calls)

    def test_file_changed_between_selection_and_upload_and_external_writer(self):
        self.choose()
        saved=self.send()["commit"]
        other=self.private.git("commit-tree",self.private.git("rev-parse",saved+"^{tree}"),"-p",saved,"-m","other")
        self.private.git("update-ref","refs/heads/source/engine",other,saved)
        (self.pick/self.name).write_bytes(b"x=3")
        self.choose()
        self.assertEqual(self.send()["private"],"held")
        self.assertEqual(self.private.git("rev-parse","source/engine"),other)
        self.assertFalse(self.public.calls)

    def test_archive_mismatch_never_publishes(self):
        self.choose(True)
        self.identity["archive"]="b"*64
        doc=self.send()
        self.assertEqual((doc["private"],doc["public"]),("verified","held"))
        self.assertFalse(self.public.calls)


if __name__=="__main__":
    unittest.main()
