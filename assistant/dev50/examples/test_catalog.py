import runpy,sqlite3,unittest
from pathlib import Path
from eventlab.session import Session,OwnerInput
c=runpy.run_path(str(Path(__file__).with_name("catalog.py")))


class Snapshot(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.stock=c["Catalog"](["bench","stage"])
        with self.db:
            self.db.execute(c["SCHEMA"])
            self.db.executemany("INSERT INTO work VALUES (?,?,?,?,?,?,?,?,?)",
                [("bench","one",1,"left","active","去西侧签收。",0,None,"rpi"),
                 ("stage","one",1,"right","active","去东侧核对。",0,None,"rpi")])
        self.stock.update(self.db)

    def test_two_routes_one_handle_per_channel(self):
        for who,expected,other in [("left","西侧","东侧"),("right","东侧","西侧")]:
            for poll in (True,False):
                box=self.stock.inbox(who)
                out=[]
                for account in self.stock.channels:
                    port=box.tasks(account)
                    if poll:port.refresh(["one"])
                    else:port.notify("one")
                    self.assertEqual(port.notify("one").result,"unchanged")
                box.close()
                r=Session(box,track_mail=True,receiver=lambda n:out.append(n.text)or True).run(None,max_calls=0)
                self.assertEqual(r["alerts"],1)
                self.assertIn(expected,out[0])
                self.assertNotIn(other,str(out))

    def test_revoke_before_consumer_does_not_need_a_new_notification(self):
        box=self.stock.inbox("left")
        box.tasks("bench").notify("one")
        with self.db:self.db.execute("UPDATE work SET revision=2,principal='right' WHERE channel='bench'")
        self.stock.update(self.db)
        OwnerInput(box).post(1,"查来信 西侧")
        box.close()
        out=[]
        r=Session(box,track_mail=True,receiver=lambda n:out.append(n)or True).run(None,max_calls=0)
        self.assertEqual(r["alerts"],0)
        self.assertFalse(any("去西侧"in n.text for n in out))
        self.assertTrue(any("未读取正文"in n.text for n in out))

    def test_same_revision_conflict_can_only_be_resolved_by_a_new_version(self):
        for who in ("right","left"):
            with self.db:self.db.execute("UPDATE work SET principal=? WHERE channel='bench'",(who,))
            with self.assertRaises(ValueError):self.stock.update(self.db)
            with self.assertRaises(ValueError):self.stock.current("bench","one")
        with self.db:self.db.execute("UPDATE work SET revision=2 WHERE channel='bench'")
        self.stock.update(self.db)
        self.assertEqual(self.stock.current("bench","one").revision,2)

    def test_missing_snapshot_cannot_keep_disclosing_old_records(self):
        with self.db:self.db.execute("DELETE FROM work WHERE channel='stage'")
        with self.assertRaises(ValueError):self.stock.update(self.db)
        with self.assertRaises(ValueError):self.stock.current("bench","one")

    def test_uncommitted_input_does_not_authorize_read(self):
        self.db.execute("UPDATE work SET revision=2,access=''")
        with self.assertRaises(ValueError):self.stock.update(self.db)
        with self.assertRaises(ValueError):self.stock.current("bench","one")
        self.db.commit()
        self.stock.update(self.db)
        item=self.stock.current("bench","one")
        self.assertFalse(item.push or item.read or item.invalidate)

    def test_unrecognized_acl_is_not_a_default_grant(self):
        with self.db:self.db.execute("UPDATE work SET access='all',revision=2")
        with self.assertRaises(ValueError):self.stock.update(self.db)
        with self.assertRaises(ValueError):self.stock.current("stage","one")

if __name__=="__main__":unittest.main()
