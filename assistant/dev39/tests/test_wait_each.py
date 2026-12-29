"""Wait_each exists to separate waiting from cross-item batch review."""
import importlib.util
import unittest
from pathlib import Path

from eventlab.feeds import stream
from eventlab.model import Reply
from eventlab.scoring import measure

ROOT = Path(__file__).resolve().parents[1]
path = ROOT / "experiments/2026-12-25-lifecycle/wait_each.py"
spec = importlib.util.spec_from_file_location("wait_each_experiment", path)
WAIT_EACH = importlib.util.module_from_spec(spec)
spec.loader.exec_module(WAIT_EACH)


class WaitEachTests(unittest.TestCase):
    def test_dense_is_reviewed_one_card_per_call_not_merged(self):
        run = WAIT_EACH.simulate_wait_each(stream("dense"), service=10)
        m = measure(run, "dense")
        self.assertEqual(run["method"], "wait_each")
        self.assertEqual((m["timely"], m["late"], m["missed"], m["requests"]), (4, 0, 0, 4))
        self.assertEqual([c["cards"] for c in run["calls"]], [1, 1, 1, 1])

    def test_waiting_alone_drops_invalidated_candidate_without_loss(self):
        run = WAIT_EACH.simulate_wait_each(stream("change"), service=350)
        m = measure(run, "change")
        self.assertEqual((m["timely"], m["timely_fresh"], m["late"], m["requests"]), (2, 1, 0, 4))
        self.assertEqual([c["kind"] for c in run["calls"]], ["event", "chat", "event", "chat"])

    def test_realtime_adapter_uses_single_card_jobs(self):
        def reply(job):
            return Reply('{"show":[1]}') if job.kind == "event" else Reply("answered")

        run = WAIT_EACH.realtime_wait_each(stream("dense"), reply)
        self.assertEqual(len(run["notifications"]), 4)
        self.assertEqual([c["cards"] for c in run["calls"]], [1, 1, 1, 1])


if __name__ == "__main__":
    unittest.main()
