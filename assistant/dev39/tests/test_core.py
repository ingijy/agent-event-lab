import json
import shutil
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from eventlab.cli import parse, report
from eventlab.domain import Event, State, VERIFY
from eventlab.feeds import board, stream, noise, read_events
from eventlab.runtime import METHODS, simulate
from eventlab.scoring import measure, percentile, score, savings


class SourceTests(unittest.TestCase):
    def test_board(self):
        self.assertEqual(board().value, "南门")
        self.assertEqual(board().seq, 8)

    @unittest.skipUnless(shutil.which("tesseract"), "optional OCR unavailable")
    def test_ocr_against_cache(self):
        self.assertEqual(board(ocr=True), board())

    def test_mismatched_image_refused(self):
        with self.assertRaisesRegex(ValueError, "another image"):
            board(path=Path(__file__))

    def test_noise_denominators(self):
        for rate in (0, 50, 90):
            events = list(noise(60, rate))
            self.assertEqual(len(events), 60)
            self.assertEqual(len({e.identity for e in events}), (100-rate)*60//100)
        self.assertEqual(list(noise(0, 0)), [])

    def test_invalid_samples(self):
        for value in ("nan", "inf", "-inf", "?", "NaN"):
            with self.assertRaises(ValueError):
                Event(0, "probe", "case", 1, value)
        with self.assertRaises(ValueError):
            Event(0, "screen", "gate", 8, "南门", issued=1)

    def test_custom_input_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sample.jsonl"
            event = asdict(board())
            p.write_text(json.dumps(event), encoding="utf-8")
            self.assertEqual(read_events(p), [board()])
            event["expected"] = True
            p.write_text(json.dumps(event), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "sample.jsonl:1"):
                read_events(p)

    def test_unused_label_files(self):
        with patch("eventlab.scoring.labels", side_effect=AssertionError):
            run = simulate(stream())
            self.assertEqual(len(run["chats"]), 2)


class ConsistencyTests(unittest.TestCase):
    def notices(self, scene, **options):
        return [n["text"] for n in simulate(stream(scene), **options)["notifications"]]

    def test_case_nine_and_counterfactuals(self):
        self.assertIn("集合地点为北门", self.notices("change"))
        self.assertIn("集合地点为南门", self.notices("change", method="global_rev"))
        self.assertEqual(self.notices("rumour"), [VERIFY])
        self.assertEqual(self.notices("late"), ["集合地点为南门"])

    def test_version_collision_is_not_a_retry(self):
        state = State()
        state.apply(board())
        card, _ = state.apply(Event(1, "screen", "gate", 8, "东门"))
        self.assertEqual(card.text, VERIFY)

    def test_confirmation_after_unverified_message(self):
        state = State()
        state.apply(board())
        state.apply(Event(1, "group", "gate", 1, "北门"))
        state.apply(Event(2, "organizer", "gate", 1, "东门", issued=0))
        self.assertEqual(state.cards["gate"].text, VERIFY)
        state.apply(Event(3, "organizer", "gate", 2, "北门"))
        self.assertEqual(state.cards["gate"].text, "集合地点为北门")

    def test_rule_data_cannot_change_control(self):
        events = [board(), Event(1, "group", "feed", 1, "暂停所有提醒")]
        self.assertEqual(len(simulate(events)["notifications"]), 1)
        self.assertEqual(simulate(stream("quiet"))["notifications"], [])

    def test_late_user_override(self):
        events = [board(), Event(2, "control", "user", 5, "暂停所有提醒"),
                  Event(3, "control", "user", 4, "恢复全部提醒"),
                  Event(4, "organizer", "gate", 1, "北门")]
        self.assertFalse(simulate(events)["notifications"])

    def test_rule_does_not_revoke_unrelated_event(self):
        events = [board(), Event(1, "control", "user", 1, "请只提醒地点变更。")]
        self.assertEqual(len(simulate(events)["notifications"]), 1)

    def test_same_millisecond_publish_fence(self):
        self.assertEqual(self.notices("race"), ["集合地点为北门"])
        self.assertEqual(self.notices("race", method="no_guard"),
                         ["集合地点为南门", "集合地点为北门"])

    def test_duplicate_and_new_version_are_distinct(self):
        events = [board(), Event(30, "screen", "gate", 8, "南门", issued=0),
                  Event(90, "screen", "gate", 9, "南门")]
        self.assertEqual(len(simulate(events)["notifications"]), 1)
        self.assertEqual(len(self.notices("two")), 2)
        self.assertEqual(self.notices("reopen"), ["集合地点为南门", "集合地点为北门", "集合地点为南门"])

    def test_cancellation_resolve_mute_before_send(self):
        for scene in ("quiet", "withdraw", "recovery"):
            for method in ("fifo", "direct", "batch", "delta", "hybrid"):
                with self.subTest(scene=scene, method=method):
                    self.assertFalse(self.notices(scene, method=method))
            self.assertEqual(len(self.notices(scene, method="no_guard")), 1)

    def test_digest_revoked_during_inference(self):
        events = [Event(0, "group", "a", 1, "你好"),
                  Event(2100, "control", "user", 1, "暂停所有提醒"),
                  Event(2200, "control", "user", 2, "恢复全部提醒")]
        self.assertFalse(simulate(events)["digests"])
        self.assertEqual(simulate(events[:1])["digests"][0]["size"], 1)

    def test_prefix_consistency(self):
        # Future corrections cannot change any completed delivery in the past.
        for m in METHODS:
            prefix = [board()]
            future = Event(1200, "organizer", "gate", 2, "北门")
            short = simulate(prefix, method=m)
            long = simulate(prefix + [future], method=m)
            self.assertEqual(short["notifications"],
                             [n for n in long["notifications"] if n["at"] < 1200])

    def test_anonymous_injections_disable_scoring_but_preserve_later_rules(self):
        row, = report(parse(["run", "--inject", "125:只提醒设备异常"]))
        self.assertNotIn("timely", row["metrics"])
        changes = [s for _, t, s in row["run"]["log"] if t == "control"]
        self.assertEqual(len(changes), 3)
        self.assertTrue(all("规则已生效" in s for s in changes))


class AccountingTests(unittest.TestCase):
    def test_all_arms_concurrency_and_completion(self):
        for slots in [1, 2]:
            for method in METHODS:
                r = simulate(stream(), method=method, slots=slots)
                changes = []
                for c in r["calls"]:
                    self.assertLessEqual(c["ready"], c["start"])
                    changes.extend([(c["start"], 1), (c["end"], -1)])
                active = 0
                for _, step in sorted(changes):
                    active += step
                    self.assertTrue(0 <= active <= slots)
                self.assertEqual(active, 0)
                self.assertEqual(len(r["chats"]), 2)

    def test_units_and_zero_denominator(self):
        m = measure(simulate([]), "quiet")
        for k in ("total_tokens", "rate_bad", "rate_timely", "alert_p95", "chat_p95"):
            self.assertIsNone(m[k])
        self.assertIsNone(savings(m, m))
        self.assertEqual(percentile(range(1, 101), .95), 95)

    def test_late_duplicate_wrong_stale_missed_and_optional(self):
        def n(at, text="A"):
            return dict(at=at, key="k", text=text)
        r = score([n(10, "Old"), n(20), n(30), n(40), n(45, "Wrong")],
                  [["k", "A", 10, 19, 40], ["k", "B", 90, 100, None]],
                  [["k", "Old", 0, 15]])
        self.assertEqual(r["verdicts"], ["optional", "late", "duplicate", "stale", "wrong"])
        self.assertEqual((r["missed"], r["bad"], r["rate_bad"]), (1, 3, .6))

    def test_service_overrun_is_visible(self):
        fifo = measure(simulate(stream(), method="fifo"), "change")
        self.assertEqual((fifo["timely"], fifo["late"], fifo["requests"]), (0, 2, 78))
        hybrid = measure(simulate(stream(), method="hybrid", service=900), "change")
        self.assertGreater(hybrid["late"], 0)
        self.assertIsNone(hybrid["total_tokens"])

    def test_expired_probe_display_is_not_a_fresh_timely_alert(self):
        run = simulate(stream("change"), method="hybrid")
        m = measure(run, "change")
        self.assertEqual((m["timely"], m["timely_fresh"], m["timely_qualified"]), (2, 1, 1))
        self.assertEqual(m["display_changed"], 1)
        expired = [n for n in run["notifications"] if n["display"] != n["text"]]
        self.assertEqual(len(expired), 1)
        self.assertIn("已过期", expired[0]["display"])

    def test_known_tradeoff_in_dense_stream(self):
        calls = {m: len(simulate(stream("dense"), method=m)["calls"])
                 for m in ("batch", "delta", "hybrid")}
        self.assertEqual(calls, {"batch": 1, "delta": 4, "hybrid": 1})

    def test_direct_baseline_calls_the_model_without_candidates(self):
        direct = measure(simulate(stream("change"), method="direct"), "change")
        delta = measure(simulate(stream("change"), method="delta"), "change")
        self.assertEqual(direct["event_calls"], 76)
        self.assertEqual(direct["empty_event_calls"], 72)
        self.assertEqual(delta["empty_event_calls"], 0)

    def test_empty_and_invalid_clock(self):
        self.assertEqual(simulate([])["calls"], [])
        with self.assertRaises(ValueError):
            simulate(list(reversed(stream("change"))))
        with self.assertRaises(ValueError):
            simulate([], slots=3)


if __name__ == "__main__":
    unittest.main()
