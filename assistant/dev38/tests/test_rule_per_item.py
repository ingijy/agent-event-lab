"""The nearest deadline for an individual card beats inheriting a shared flush timer."""
import importlib.util
import unittest
from pathlib import Path

from eventlab.domain import Event
from eventlab.feeds import board, stream
from eventlab.runtime import simulate
from eventlab.scoring import measure

ROOT = Path(__file__).resolve().parents[1]
path = ROOT / "experiments/2026-12-25-lifecycle/rule_per_item.py"
spec = importlib.util.spec_from_file_location("rule_per_item_experiment", path)
RULE_PER_ITEM = importlib.util.module_from_spec(spec)
spec.loader.exec_module(RULE_PER_ITEM)


class RulePerItemTests(unittest.TestCase):
    def test_minimal_late_item_is_not_flushed_by_an_earlier_items_timer(self):
        events = [board(), Event(370, "inbox", "paper", 1, "@我 请确认清单"),
                  Event(425, "control", "prefs", 1, "只提醒地点变更")]
        old = simulate(events, method="rule_first", window=800)
        new = RULE_PER_ITEM.simulate_rule_per_item(events, window=800)
        self.assertEqual([n["key"] for n in old["notifications"]], ["gate", "paper"])
        self.assertEqual([n["key"] for n in new["notifications"]], ["gate"])

    def test_a_late_inbox_item_does_not_inherit_earlier_flushes(self):
        events = stream("change")
        old = measure(simulate(events, method="rule_first", window=800), "change")
        new = measure(RULE_PER_ITEM.simulate_rule_per_item(events, window=800), "change")
        self.assertEqual(old["timely_fresh"], new["timely_fresh"])
        self.assertEqual((old["optional"], new["optional"]), (1, 0))

    def test_per_item_strategy_keeps_required_alerts_in_default_scene(self):
        run = RULE_PER_ITEM.simulate_rule_per_item(stream("change"))
        m = measure(run, "change")
        self.assertEqual(run["method"], "rule_per_item")
        self.assertEqual((m["timely_fresh"], m["missed"], m["bad"]), (2, 0, 0))


if __name__ == "__main__":
    unittest.main()
