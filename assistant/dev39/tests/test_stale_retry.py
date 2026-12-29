import unittest

from eventlab.domain import Event, State, VERIFY
from eventlab.runtime import simulate
from experiments.conflict_orders import enumerate_orders


def case(update):
    return [Event(0, "screen", "gate", 1, "南门"),
            Event(130, "organizer", "gate", 1, update),
            Event(200, "screen", "gate", 1, "东门", issued=0),
            Event(210, "chat", "q", 1, "现在去哪个门？")]


class LateConflictTests(unittest.TestCase):
    def test_older_same_version_disagreement_does_not_replace_update_or_cancel(self):
        for mode in ("direct", "stable", "hybrid", "rule_first"):
            for update in ("北门", "取消"):
                with self.subTest(mode=mode, update=update):
                    run = simulate(case(update), method=mode, service=500, facts=True)
                    expected = "集合地点为北门。" if update == "北门" else "地点尚未确认。"
                    self.assertEqual(run["chats"][0]["answer"], expected)
                    notices = [n["display"] for n in run["notifications"]]
                    self.assertEqual(notices, ["集合地点为北门"] if update == "北门" else [])

    def test_both_issue_times_determine_whether_newer_evidence_exists(self):
        for a, b in ((0, 101), (100, 0), (101, 0), (99, 100)):
            state = State()
            state.apply(Event(110, "screen", "gate", 1, "南门", a))
            state.apply(Event(120, "organizer", "gate", 1, "北门", 100))
            state.apply(Event(130, "screen", "gate", 1, "东门", b))
            self.assertEqual(state.conflict_at, max(a, b))
            self.assertEqual(state.cards["gate"].text, VERIFY)

    def test_paused_conflict_does_not_reopen_from_older_retransmission(self):
        state = State()
        for event in [Event(0, "screen", "gate", 1, "南门"),
                      Event(100, "group", "gate", 1, "东门"),
                      Event(110, "control", "prefs", 1, "暂停所有提醒"),
                      Event(120, "control", "prefs", 2, "恢复全部提醒")]:
            state.apply(event)
        card, _ = state.apply(Event(130, "screen", "gate", 1, "北门", 0))
        self.assertIsNone(card)
        self.assertNotIn("gate", state.cards)
        self.assertEqual(state.conflict_at, 100)

    def test_arrival_order_does_not_change_the_final_answer(self):
        self.assertEqual(enumerate_orders(), {
            k: dict(total=n, card_wrong=0, answer_wrong=0)
            for k, n in (("newer", 6000), ("equal", 3600), ("older", 8400))})
