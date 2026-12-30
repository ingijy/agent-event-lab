"""The no-review control must expose every survivor, with no phantom model bill."""
from itertools import groupby
from pathlib import Path
import unittest
from unittest.mock import patch

from eventlab.triage import Review, eligible
from experiments import recheck
from experiments.analyze_factors import changes, inspect
from experiments.analyze_mixed import verify_bill
from experiments.factor_cost import cheapest, decisions
from experiments.factors import ARMS, LIMITS, Factor, schedule
from experiments.report_roles import read
from experiments.run_mixed import prepare

ROOT = Path(__file__).resolve().parents[1]


def jobs(arm, role, events, mode):
    engine = Factor(arm, role, mode)
    for e in events:
        engine.arrive(e)
        engine.flush(e.at)
        if engine.reads:
            engine.commit_reads(engine.prepare_reads(e.at), e.at, e.at)
    while engine.timer() is not None:
        engine.flush(engine.timer())
    requests = [engine.take(3000) for _ in range(len(engine.pending))]
    return engine, requests


class FactorTests(unittest.TestCase):
    def test_mask_produces_no_new_hits_even_if_the_rerun_does(self):
        truth = {0, 3}
        a = dict(chosen={0: 10, 1: 20, 4: 12}, need=truth)
        c = dict(chosen={3: 30, 5: 4}, need=truth, excluded={0, 1})
        self.assertEqual(decisions([{"A": a, "C": c}]),
                         dict(a_tp=1, a_fp=2, masked_tp=0, masked_fp=1, c_tp=1, c_fp=1,
                              gained=1, lost=0, added_false=1, removed_false=1))

    def test_loss_breakpoints_include_ties_singletons_and_equal_slopes(self):
        rows = {"A": (0, 4), "B": (1, 2), "C": (2, 0), "D": (2, 2), "E": (2, 0)}
        self.assertEqual(cheapest(rows), {"A": ["0", "1/2"], "B": ["1/2", "1/2"],
                                          "C": ["1/2", None], "E": ["1/2", None]})
        self.assertEqual(cheapest({"X": (0, 2), "Y": (0, 0)}), {"X": ["0", "0"], "Y": ["0", None]})
        self.assertEqual(cheapest({"X": (2, 2), "Y": (0, 0)}), {"Y": ["0", None]})

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "factors-public-8b.jsonl").is_file(),
        "Archive required: factors-public-8b.jsonl",
    )
    def test_control_losing_one_notification_or_billing_group_work_is_rejected(self):
        rows, _ = read(ROOT / "evidence/factors-public-8b.jsonl")
        _, _, _, role, events, _ = next(schedule(prepare("example", ROOT)))
        group = {e.key: e for e in events if e.source == "group"}
        trials = {x["factor"]: x for x in rows if x["kind"] == "trial" and x["case"] == 0}
        row = trials["E"]
        run = row["run"]
        verify_bill(row, run, group, rule_only=True)
        gone = next(x for x in run["notifications"] if x["key"].startswith("group/"))
        run["notifications"].remove(gone)
        with self.assertRaisesRegex(ValueError, "missing or repeated"):
            verify_bill(row, run, group, rule_only=True)
        with self.assertRaises(ValueError):
            inspect(row, events, role, set())
        wrong = dict(trials["D"], factor="E")
        with self.assertRaisesRegex(ValueError, "unexpected group review"):
            verify_bill(wrong, wrong["run"], group, rule_only=True)

    def test_public_recheck_rejects_a_substituted_scope_before_reading_inputs(self):
        from io import BytesIO
        report = BytesIO(b'{"kind":"host","mode":"development"}\n')
        with patch.object(Path, "open", return_value=report), \
                patch.object(recheck.analyze_mixed, "analyze", side_effect=AssertionError("read inputs")):
            with self.assertRaisesRegex(ValueError, "scope"):
                recheck.comparisons(False)

    def test_common_work_and_prompt_identity(self):
        budget = 1
        cases = schedule(prepare("example", ROOT))
        for case, group in groupby(cases, key=lambda r: r[:2]):
            tasks = list(group)
            self.assertEqual(sorted(r[-1] for r in tasks), list(ARMS))
            self.assertTrue(all(r[3:5] == tasks[0][3:5] for r in tasks))
            singles = {}
            for _, _, arm, role, events, mode in tasks:
                engine, requests = jobs(arm, role, events, mode)
                budget += len(requests)
                reviews = [r for r in requests if isinstance(r, Review)]
                messages = [e for e in events if e.source == "group"]
                expected = [e.key for e in messages if mode in "AB" or eligible("two", e.value, role)]
                sent = [e.key for r in reviews for e in r.events]
                self.assertEqual(sent, [] if mode == "E" else expected)
                self.assertFalse(engine.unstarted or engine.buffer)
                self.assertEqual(sum(r.kind == "chat" for r in requests), 2)
                self.assertEqual(len(requests), len(reviews)+2)
                notifications = engine.out["notifications"]
                self.assertEqual([r["key"] for r in notifications if not r["key"].startswith("group/")],
                                 ["gate", "urgent", "case"])
                self.assertEqual([r["key"] for r in notifications if r["key"].startswith("group/")],
                                 ["group/"+k for k in expected] if mode == "E" else [])
                if mode in "AC":
                    self.assertTrue(all(len(r.events) == 1 and r.ready == r.events[0].at for r in reviews))
                    singles[mode] = {r.events[0].key: r.messages() for r in reviews}
            self.assertTrue(all(singles["A"][k] == item for k, item in singles["C"].items()))
        self.assertLessEqual(budget, LIMITS["example"])

    def test_saturating_input_still_conserves_every_allowed_item(self):
        corpus = [dict(messages=["@我 请查看文件"]*24, profiles=["甲", "乙"])]*3
        budget = 1
        for _, _, arm, role, events, mode in schedule({"06": corpus, "10": corpus}):
            engine, requests = jobs(arm, role, events, mode)
            budget += len(requests)
            self.assertFalse(engine.out["excluded"])
            self.assertEqual(len(requests), 2+(24 if mode in "AC" else 0 if mode == "E" else 3))
            self.assertEqual(len(engine.out["notifications"]), 27 if mode == "E" else 3)
        self.assertLessEqual(budget, LIMITS["development"])
        with self.assertRaises(ValueError):
            Factor("local", "测试", "E")

    def test_delayed_true_positives_do_not_count_as_equal_delivery(self):
        def result(chosen):
            return dict(n=5, need={0, 1, 2}, chosen=chosen)
        a = result({0: 5, 1: 5, 2: 1600, 3: 10})
        b = result({0: 1501, 2: 1500, 4: 60})
        self.assertEqual(changes([a], [b]), dict(gained=0, lost=1, added_false=1, removed_false=1,
                                                 timely_gained=1, timely_lost=2))
