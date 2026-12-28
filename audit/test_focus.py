"""Synthetic cover for explicitly selected, budgeted read-only views."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parent))
import focus


class Focus(unittest.TestCase):
    def test_changed_fields_do_not_return_the_baseline_or_unchanged_text(self):
        a={"description":"unchanged"*500,"n":0,"prior":"old-only","ok":True,"unknown":None}
        b=dict(a,n=False,prior="now",ok=True)
        selection=dict(before=focus.encode(a).encode(),fields=["/description","/n","/prior","/unknown"],changed_only=True)
        out=focus.view(focus.encode(b).encode(),**selection)
        self.assertEqual((out["requested"],out["changed"],out["partial"]),(4,2,False))
        self.assertIs(out["items"][0][1],False)
        self.assertEqual(out["items"][1],["/prior","now"])
        self.assertNotIn("old-only",focus.encode(out))
        self.assertNotIn("unchangedunchanged",focus.encode(out))
        self.assertEqual(focus.view(selection["before"],**selection)["items"],[])
        b["description"]="changed"*600
        self.assertTrue(focus.view(focus.encode(b).encode(),**selection)["partial"])

    def test_changed_fields_fail_closed_on_missing_or_ambiguous_evidence(self):
        for old,new in ((b'{}',b'{}'),(b'{"n":1}',b'{}'),(b'{}',b'{"n":null}'),
                        (b'{"n":0,"n":0}',b'{"n":0}'),(None,b'{"n":1}')):
            with self.assertRaises((KeyError,ValueError)):
                focus.view(new,before=old,fields=["/n"],changed_only=True)
        with self.assertRaises(ValueError):
            focus.view(b'{}',before=b'{}',changed_only=True)

    def test_access_time_only_versus_changed_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp).resolve()/"one"
            p.write_bytes(b"record")
            stat=p.stat()
            def version(change):
                return SimpleNamespace(st_dev=stat.st_dev,st_ino=stat.st_ino,st_size=stat.st_size,
                                       st_mtime_ns=stat.st_mtime_ns+change,st_ctime_ns=stat.st_ctime_ns,
                                       st_atime_ns=stat.st_atime_ns+1)
            with patch.object(focus.os,"fstat",return_value=version(0)):
                self.assertEqual(focus.read(p),b"record")
            with patch.object(focus.os,"fstat",side_effect=[version(0),version(1)]):
                with self.assertRaises(ValueError):
                    focus.read(p)

    def test_fields_preserve_zero_false_missing_and_unknown(self):
        sample=b'{"a/b":[null,0,false,{"~":3}],"private":"test-only"}'
        r=focus.view(sample,fields=["/a~1b/1","/a~1b/2","/a~1b/0","/a~1b/3/~0"])
        self.assertEqual([v for k,v in r["items"]],[0,False,None,3])
        self.assertIs(r["items"][1][1],False)
        self.assertNotIn("test-only",focus.encode(r))
        with self.assertRaises(KeyError):
            focus.view(sample,fields=["/missing"])
        with self.assertRaises(ValueError):
            focus.view(b'{"k":0,"k":1}',fields=["/k"])

    def test_only_explicit_bytes_and_full_hash(self):
        image=b"\x00\x01\x02"
        self.assertTrue(focus.view(image,before=image)["unchanged"])
        self.assertFalse(focus.view(image,before=b"other")["unchanged"])
        with self.assertRaises(ValueError):
            focus.view(image,known="abc")
        with self.assertRaises(ValueError):
            focus.view(image,find=["x"])
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp).resolve()/"sample.bin"
            path.write_bytes(image)
            self.assertEqual(focus.read(path),image)
            self.assertEqual(list(path.parent.iterdir()),[path])
            with self.assertRaises(ValueError):
                focus.read(path.parent)

    def test_literal_with_context_and_no_hit(self):
        data="开始\n第一条不符\n第二条不符\n结束\n别处".encode()
        r=focus.view(data,find=["不符"],context=1)
        self.assertEqual([k for k,v in r["items"]],[1,2,3,4])
        self.assertEqual(r["matches"],2)
        self.assertEqual(focus.view(data,find=[".*"])["matches"],0)
        self.assertEqual(focus.view(data,lines=(1,1))["items"],[[1,"开始"]])

    def test_partial_never_silently_truncates(self):
        data=b"one\n"+b"z"*4000+b"\nthree"
        result=focus.view(data,lines=(1,3),limit=500)
        self.assertEqual(result["items"],[[1,"one"]])
        self.assertTrue(result["partial"])
        self.assertEqual(result["next_line"],2)
        self.assertLessEqual(len(focus.encode(result)),500)
        self.assertTrue(focus.view(json.dumps({"s":"x"*3000}).encode(),fields=["/s"])["partial"])
        with self.assertRaises(ValueError):
            focus.view(data,lines=(1,4))


if __name__=="__main__":
    unittest.main()
