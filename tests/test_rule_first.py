import unittest

from eventlab.feeds import SCENES, stream
from eventlab.model import Reply
from eventlab.runtime import realtime, simulate
from eventlab.scoring import measure


class RuleFirstTests(unittest.TestCase):
    def test_deterministic_cards_never_enter_the_model_loop(self):
        for scene in SCENES:
            with self.subTest(scene=scene):
                run = simulate(stream(scene), method="rule_first")
                self.assertTrue(all(c["kind"] in {"chat", "digest"} for c in run["calls"]))
                m = measure(run, scene)
                self.assertEqual((m["timely"], m["expected"], m["late"], m["missed"], m["bad"]),
                                 (m["expected"], m["expected"], 0, 0, 0))

    def test_coalescing_window_removes_transient_initial_gate(self):
        run = simulate(stream("change"), method="rule_first")
        self.assertNotIn("集合地点为南门", [n["text"] for n in run["notifications"]])
        self.assertEqual(measure(run, "change")["optional"], 0)

    def test_refusing_model_cannot_drop_rule_cards(self):
        def refuse(job):
            return Reply('{"show":[]}')

        run = realtime(stream("dense"), refuse, method="rule_first")
        m = measure(run, "dense")
        self.assertEqual(run["calls"], [])
        self.assertEqual((m["timely"], m["missed"]), (4, 0))


if __name__ == "__main__":
    unittest.main()
