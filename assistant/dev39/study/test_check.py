import json
import unittest

from check import ROOT, decide, inspect, score_boundary


class StudyTests(unittest.TestCase):
    def setUp(self):
        self.pairs = json.loads((ROOT / "pairs.json").read_text(encoding="utf-8"))
        self.ref = json.loads((ROOT / "reference.json").read_text(encoding="utf-8"))

        self.boundary = json.loads((ROOT / "boundary.json").read_text(encoding="utf-8"))
        self.boundary_ref = {"09": self.ref.pop("09")}

    def test_cross_source_counterexample_is_reproducible(self):
        result = score_boundary(self.boundary, self.boundary_ref)
        self.assertEqual(result, ("replace", "send", "replace"))

    def test_distinct_branches_and_counterexamples(self):
        rows, ceiling = inspect(self.pairs, self.ref)
        self.assertEqual((len(rows), ceiling), (8, 4))
        self.assertEqual([k for k, y, p in rows if y != p[2]], ["03", "07"])
        self.assertEqual([k for k, y, p in rows if y != p[3]], [])

    def test_relabelling_changes_score_but_not_predictions(self):
        before, _ = inspect(self.pairs, self.ref)
        self.ref["04"]["action"] = "send"
        after, ceiling = inspect(self.pairs, self.ref)
        self.assertEqual(ceiling, 5)
        self.assertEqual([row[2] for row in before], [row[2] for row in after])

    def test_reject_orphan_and_duplicate(self):
        with self.assertRaises(ValueError):
            inspect(self.pairs[:-1], self.ref)
        with self.assertRaises(ValueError):
            inspect(self.pairs + self.pairs[:1], self.ref)

    def test_irrelevant_update_and_unchanged_content(self):
        draft = dict(item="train", rev=3, text="Gate 2")
        changes = [
            dict(kind="edit", item="train", rev=4, text="Gate 2"),
            dict(kind="settled", item="bus", rev=8),
            dict(kind="settled", item="train", rev=2),
        ]
        for update in changes:
            with self.subTest(update=update):
                self.assertEqual(decide(draft, update, check_revision=True), "send")

    def test_equal_version_does_not_overwrite(self):
        draft = dict(item="train", rev=3, text="Gate 2")
        retry = dict(kind="edit", item="train", rev=3, text="Gate 2")
        self.assertEqual(decide(draft, retry, check_revision=True), "send")


if __name__ == "__main__":
    unittest.main()
