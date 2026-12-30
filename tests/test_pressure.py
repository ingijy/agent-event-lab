import unittest

from eventlab.domain import Event, watch_command
from eventlab.pressure import pressure, compare
from eventlab.runtime import simulate


class GroupTests(unittest.TestCase):
    def test_requests_may_be_in_the_middle(self):
        plain = pressure(60)
        focused = pressure(60, with_topic=True)
        self.assertEqual(plain["explicit"]["observed_push"], 3)
        self.assertEqual(plain["implicit"]["observed_push"], 0)
        self.assertEqual(focused["implicit"]["observed_push"], 3)
        self.assertEqual(focused["ordinary"]["observed_push"], 0)

    def test_shared_fixtures_across_policies(self):
        rows = compare(60)
        self.assertTrue(all(row["pushed_at_ms"] is not None for row in rows.values()))
        self.assertEqual(rows["batch"]["requests"], rows["hybrid"]["requests"])
        self.assertLess(rows["hybrid"]["content_bytes"], rows["batch"]["content_bytes"])

    def test_policy_words_inside_a_group_are_not_user_settings(self):
        rule = "关注群里关于海报的请求"
        text = "能否今晚把海报传给我？"
        self.assertEqual(watch_command(rule), "海报")
        msg = Event(1, "group", "art", 1, text)
        self.assertFalse(simulate([Event(0, "group", "other", 1, rule), msg])["notifications"])
        notices = simulate([Event(0, "control", "prefs", 1, rule), msg])["notifications"]
        self.assertEqual(notices[0]["text"], text)

    def test_withdrawal_and_edit(self):
        initial = [Event(0, "control", "prefs", 1, "关注群里关于票务的请求"),
                   Event(10, "group", "topic", 1, "请确认票务进度")]
        for edit in (Event(100, "control", "prefs", 2, "取消群聊关注"),
                     Event(100, "group", "topic", 2, "票务已完成，请忽略"),
                     Event(100, "control", "prefs", 2, "只提醒直接提到我的消息")):
            self.assertFalse(simulate([*initial, edit])["notifications"])

    def test_inbox_and_group_ids_do_not_collide(self):
        events = [Event(1, source, "task", 1, "@我 确认清单") for source in ("group", "inbox")]
        self.assertEqual(len(simulate(events)["notifications"]), 2)


if __name__ == "__main__":
    unittest.main()
