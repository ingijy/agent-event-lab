import json
import unittest
from experiments.make_start import dataset, render, review


class RecipientTests(unittest.TestCase):
    def test_precomputed_views_and_explicit_unknowns(self):
        data = dataset()
        self.assertEqual(data["views"], {"quiet": [], "allow": [2, 4, 6]})
        self.assertEqual(len(data["items"]), 6)
        payload = dict(version=1, fixture=data["digest"], choices=["now","list","unsure","now","list","now"])
        result = review(payload)
        self.assertEqual(result["unsure"], [3])
        self.assertEqual(result["quiet"]["wanted_but_listed"], [1, 4, 6])
        self.assertEqual(result["allow"], dict(wanted_but_listed=[1], unwanted_push=[2]))
        for bad in (dict(version=True), dict(choices=["now"]*5), dict(choices=["other"]*6),
                    dict(name="unneeded"), dict(fixture="0"*64)):
            with self.assertRaises(ValueError):
                review(payload | bad)

    def test_artifact_has_no_capture_or_external_requests(self):
        doc = render()
        for text in ("fetch(", "XMLHttpRequest", "localStorage", "sessionStorage", "https://", "http://"):
            self.assertNotIn(text, doc)
        self.assertEqual(doc.count('href="'), 3)
        self.assertEqual(json.loads(doc.split('type="application/json">')[1].split('</script>')[0]), dataset())
