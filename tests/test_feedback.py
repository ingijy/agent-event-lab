import copy
import json
import unittest
from pathlib import Path

from experiments.feedback import review, unique
from experiments.make_review import dataset


def vote(profile, message, value="yes", after=False):
    return dict(profile=profile, message=message, value=value, after_reveal=after)


@unittest.skipUnless(
    (Path(__file__).resolve().parents[1] / "evidence" / "public-3b-1.jsonl").is_file(),
    "Archive required: public-3b-1.jsonl",
)
class FeedbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.example = dataset()

    def setUp(self):
        self.export = dict(version=1, public_input=self.example["digest"], entries=[
            vote(1, 2), vote(2, 2, "no"), vote(1, 4, "unsure"), vote(1, 8, "no", True)])

    def test_unsure_unanswered_and_revealed_are_not_negatives(self):
        result = review(self.export, self.example)
        self.assertEqual([result[k] for k in ("unanswered", "after_reveal", "unsure_before_reveal",
                                               "determinate", "wanted")], [20, 1, 1, 2, 1])
        self.assertEqual(result["different_from_reference"], [])
        self.assertEqual(result["opposite_role_pairs"], 1)
        for metrics in result["recorded_8b_vote"].values():
            self.assertTrue(all(i == 2 for p, i in metrics["wanted_but_missing"] + metrics["unwanted_but_sent"]))
            self.assertEqual(metrics["both_match"], int(not (metrics["wanted_but_missing"] or metrics["unwanted_but_sent"])))

    def test_agreement_is_with_the_vote_not_a_relabeled_answer(self):
        prior = copy.deepcopy(self.example)
        self.export["entries"] = [vote(1, 1)]
        result = review(self.export, self.example)
        self.assertEqual(result["different_from_reference"], [[1, 1]])
        screen = result["recorded_8b_vote"]["screen"]
        self.assertEqual(screen["wanted_but_missing"], screen["wanted_but_filtered"])
        self.assertEqual(screen["wanted_but_filtered"], [[1, 1]])
        self.assertEqual(prior, self.example)

    def test_malformed_duplicate_or_other_export_is_rejected(self):
        with self.assertRaises(ValueError):
            json.loads('{"value":"no","value":"yes"}', object_pairs_hook=unique)
        for edit in (dict(entries=[]), dict(entries=[vote(1, 1), vote(1, 1)]), dict(version=True),
                     dict(public_input="bad"), dict(entries=[vote(True, 1)]), dict(entries=[vote(1, 13)]),
                     dict(entries=[vote(1, 1, "maybe")]), dict(entries=[vote(1, 1, after=0)]),
                     dict(entries=[dict(vote(1, 1), name="x")]), dict(entries=[{}]), dict(note="x")):
            with self.subTest(fields=list(edit)), self.assertRaises(ValueError):
                review({**self.export, **edit}, self.example)
