import json
import unittest

from eventlab.domain import Event, State, VERIFY
from eventlab.feeds import stream, board
from eventlab.model import Reply
from eventlab.probes import crossing, sensor
from eventlab.runtime import Engine, simulate


class TimingTests(unittest.TestCase):
    def test_scoped_expiry_and_no_resurrection(self):
        events = [Event(0, "control", "prefs", 1, "只提醒地点变更"),
                  Event(50, "control", "prefs", 2, "接下来1秒，暂停所有提醒"),
                  Event(1049, "organizer", "gate", 1, "南门"),
                  Event(1050, "organizer", "gate", 2, "北门"),
                  Event(1050, "inbox", "x", 1, "@我 请核对")]
        result = simulate(events)
        self.assertEqual([n["text"] for n in result["notifications"]], ["集合地点为北门"])

    def test_permanent_change_supersedes_expiry(self):
        state = State()
        state.apply(Event(0, "control", "prefs", 1, "接下来1秒只提醒地点变更"))
        state.apply(Event(10, "control", "prefs", 2, "暂停所有提醒"))
        state.expire(3000)
        self.assertFalse(state.allowed)

    def test_rule_while_queued_or_active(self):
        for method in ["hybrid", "direct", "batch", "stable"]:
            events = [board(), Event(250, "control", "prefs", 1, "暂停所有提醒")]
            self.assertFalse(simulate(events, method=method)["notifications"])

    def test_simultaneous_relay_rechecks_user_choice(self):
        events = [Event(1, "organizer", "gate", 1, "南门"),
                  Event(1, "control", "prefs", 1, "暂停所有提醒")]
        for method in ("relay", "stable"):
            self.assertFalse(simulate(events, method=method)["notifications"])

    def test_hybrid_two_items_one_canceled(self):
        events = stream("two") + [Event(100, "inbox", "first", 2, "已解决")]
        n, = simulate(events, method="hybrid")["notifications"]
        self.assertEqual(n["key"], "second")

    def test_current_status_replaces_a_stale_chat_at_publication(self):
        engine = Engine(method="hybrid")
        engine.arrive(board())
        engine.arrive(Event(30, "chat", "q", 1, "去哪个门？"))
        job = engine.take(30)
        engine.arrive(Event(80, "organizer", "gate", 1, "北门"))
        engine.finish(job, 30, 380, Reply("还是南门。", 60, (12, 4)))
        r, = engine.out["chats"]
        self.assertTrue(r["substituted"])
        self.assertIn("北门", r["answer"])
        self.assertNotIn("南门", r["answer"])
        self.assertEqual(engine.out["calls"][0]["usage"], (12, 4))

    def test_unrelated_reading_does_not_overwrite_a_location_reply(self):
        rows = [board(), Event(30, "chat", "q", 1, "去哪个门？"),
                Event(80, "probe", "case", 1, "23")]
        r, = simulate(rows, method="hybrid")["chats"]
        self.assertFalse(r["substituted"])

    def test_location_grid(self):
        self.assertEqual(crossing(), dict(runs=606, start_snapshot_wrong_at_end=280,
                                          wrong_when_delivered=0))

    def test_sensor_grid_and_missing_samples(self):
        result = sensor()
        self.assertEqual(result["sparse_alerts"], 0)
        self.assertFalse(result["stable"]["sent_after_dropout"])
        self.assertTrue(result["relay"]["sent_after_dropout"])
        self.assertEqual(result["stable"]["first_duration"], 260)
        self.assertEqual(result["stable"]["sent"], 75)

    def test_long_gap_does_not_count_as_continuity(self):
        events = [Event(t, "probe", "case", i+1, "34") for i, t in enumerate((0, 40, 10000))]
        self.assertFalse(simulate(events)["notifications"])

    def test_anomaly_is_not_inferred_from_old_delivery(self):
        events = [Event(t, "probe", "case", i+1, "34", issued=i*40)
                  for i, t in enumerate((1000, 1040, 1080))]
        self.assertFalse(simulate(events)["notifications"])

    def test_delayed_probe_report_cannot_claim_the_current_state(self):
        events = [Event(i*40, "probe", "case", i+1, "35") for i in range(3)]
        n, = simulate(events, method="hybrid")["notifications"]
        self.assertIn("曾记录", n["display"])
        self.assertIn("已过期", n["display"])

    def test_replay_is_deterministic(self):
        a = simulate(stream(), method="stable")
        b = simulate(stream(), method="stable")
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))

    def test_same_time_conflict_needs_a_strictly_later_record(self):
        state = State()
        state.apply(board())
        state.apply(Event(1, "organizer", "gate", 1, "北门", issued=0))
        self.assertEqual(state.cards["gate"].text, VERIFY)
        self.assertEqual(state.conflict_at, 0)
        card, reason = state.apply(Event(2, "screen", "gate", 9, "南门", issued=0))
        self.assertIsNone(card)
        self.assertEqual(reason, "待核实记录未解除")
        self.assertEqual(state.cards["gate"].text, VERIFY)
        self.assertEqual(state.conflict_at, 0)
        card, _ = state.apply(Event(3, "organizer", "gate", 2, "北门", issued=1))
        self.assertEqual(card.text, "集合地点为北门")
        self.assertIsNone(state.conflict_at)

    def test_stale_probe_report_does_not_replace_live_state(self):
        base = [Event(i * 40, "probe", "case", i + 1, "34") for i in range(3)]
        late = Event(90, "probe", "case", 4, "31", issued=-100)
        more = [Event(t, "probe", "case", i + 5, "34")
                for i, t in enumerate((130, 170, 210))]
        without = simulate(base + more, method="hybrid", service=10)
        with_late = simulate(base + [late] + more, method="hybrid", service=10)
        self.assertEqual(without["notifications"], with_late["notifications"])
        self.assertEqual(len(with_late["notifications"]), 1)
        self.assertEqual(with_late["notifications"][0]["display"],
                         with_late["notifications"][0]["text"])
        self.assertTrue(any("探头样本过旧" in text for _, tag, text in with_late["log"]
                            if tag == "probe"))


if __name__ == "__main__":
    unittest.main()
