import unittest

from eventlab.domain import Event, State
from eventlab.runtime import simulate


class SignalEvidenceTests(unittest.TestCase):
    def test_meeting_place_does_not_locate_the_user(self):
        for text in ("我在哪个门？", "我现在在哪个门？", "现在我们在哪个门？", "请问，我目前在哪个门呢？"):
            with self.subTest(text=text):
                events = [Event(0, "organizer", "gate", 1, "东门"), Event(1, "chat", "q", 1, text)]
                (answer,) = simulate(events, method="rule_first", facts=True)["chats"]
                self.assertEqual(answer.get("route"), "state")
                self.assertIn("没有定位", answer["answer"])
                for enabled in (False, True):
                    (reply,) = simulate(events, method="rule_first", facts=enabled)["chats"]
                    self.assertNotIn("东门", reply["at_start"])

    def test_meeting_destination_is_still_grounded(self):
        for text in ("我们在哪个门集合？", "我该去哪个门？", "现在去哪个门？", "我应该在哪个门？"):
            events = [Event(0, "organizer", "gate", 1, "东门"), Event(1, "chat", "q", 1, text)]
            (answer,) = simulate(events, method="rule_first", facts=True)["chats"]
            self.assertEqual(answer["answer"], "集合地点为东门。")

    def test_out_of_order_but_within_age_limit_cannot_cancel_hot_reading(self):
        state = State()
        for i in range(3):
            state.apply(Event(40*i, "probe", "case", i+1, "35"))
        _, why = state.apply(Event(85, "probe", "case", 4, "28", 10))
        self.assertTrue(state.hot)
        self.assertIn("采样时间", why)
        self.assertEqual(state.latest["probe", "case"].issued, 80)
        self.assertIn("35.0", state.read("probe", "当前温度多少", 90))
        state.apply(Event(95, "probe", "case", 5, "28", 90))
        self.assertFalse(state.hot)

    def test_replaying_a_sample_with_new_transport_sequence_is_not_continuity(self):
        events = [Event(i*30, "probe", "case", i+1, "34", 0) for i in range(3)]
        self.assertFalse(simulate(events, method="relay")["notifications"])

    def test_batched_delivery_of_three_distinct_samples_is_permitted(self):
        events = [Event(85, "probe", "case", i+1, "34", 40*i) for i in range(3)]
        self.assertEqual(len(simulate(events, method="relay")["notifications"]), 1)
