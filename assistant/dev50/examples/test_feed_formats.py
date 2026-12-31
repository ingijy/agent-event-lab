"""Small transfer tests of the same journal through two file formats."""
from io import StringIO
from pathlib import Path
from runpy import run_path
import sqlite3
import unittest

m = run_path(str(Path(__file__).with_name("catalog.py")))
header = "queue\tslot\trevision\towner\tstage\tbody\tfrom_ms\tto_ms\taccess\n"
one = "studio\tclip\t7\tmei\tready\t录音改到东厅\t12\t900\tri\n"


class TextFeed(unittest.TestCase):
    def test_file_and_sqlite_expose_the_same_authority(self):
        store=m["Catalog"](["studio"])
        a=store.update_tsv(StringIO(header+one))
        original=store.current("studio","clip")
        self.assertTrue(original.read and original.invalidate)
        self.assertFalse(original.push)
        with sqlite3.connect(":memory:") as db:
            db.execute(m["SCHEMA"])
            db.execute("INSERT INTO work VALUES (?,?,?,?,?,?,?,?,?)",
                       ("studio","clip",7,"mei","active","录音改到东厅",12,900,"ri"))
            db.commit()
            self.assertEqual(store.update(db),a)
            self.assertEqual(store.current("studio","clip"),original)
        db.close()

    def test_malformed_update_cannot_leave_previous_rights_enabled(self):
        store=m["Catalog"](["studio"])
        for bad in [header+one+one,header,header+one.replace("studio","private"),
                    header+one.replace("ri","x"),header+one.replace("ready","unknown"),one]:
            store.update_tsv(StringIO(header+one))
            with self.assertRaises(ValueError):store.update_tsv(StringIO(bad))
            with self.assertRaises(ValueError):store.current("studio","clip")

    def test_no_silent_reuse_after_same_revision_conflict(self):
        store=m["Catalog"](["studio"])
        store.update_tsv(StringIO(header+one))
        for row in [one.replace("mei","someone"),one]:
            with self.assertRaises(ValueError):store.update_tsv(StringIO(header+row))
            with self.assertRaises(ValueError):store.current("studio","clip")
        store.update_tsv(StringIO(header+one.replace("7","8").replace("ready","removed")))
        self.assertEqual(store.current("studio","clip").state,"cancelled")


if __name__=="__main__":
    unittest.main()
