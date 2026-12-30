import unittest

from eventlab.domain import Event
from eventlab.runtime import simulate_engine
from eventlab.preview import PreviewEngine


class PreviewTests(unittest.TestCase):
    def test_preview_counts_and_bounded_evidence(self):
        events = [Event(i, "group", f"m{i}", 1, "进度" + str(i)) for i in range(25)]
        events.append(Event(30, "group", "m23", 2, "新进度" + "a" * 200))
        engine = PreviewEngine()
        run = simulate_engine(events, engine)
        value, = run["digests"]
        self.assertEqual((value["size"], value["omitted"], len(value["samples"])), (25, 17, 8))
        self.assertEqual(value["samples"][-1]["seq"], 2)
        self.assertEqual(value["samples"][-1]["key"], "m23")
        self.assertIn("节选", value["text"])
        self.assertNotIn("进度23", value["text"])
        self.assertNotIn("a" * 170, value["text"])
        self.assertFalse(run["calls"])

    def test_promotion_or_pause_at_deadline_is_not_previewed(self):
        start = [Event(0, "group", "m", 1, "过期项目"), Event(10, "group", "k", 1, "有效信息")]
        for e in [Event(2000, "group", "m", 2, "@我 新项目"),
                  Event(2000, "control", "rule", 1, "暂停所有提醒")]:
            result = simulate_engine(start + [e], PreviewEngine())
            if e.source == "group":
                preview, = result["digests"]
                self.assertEqual((preview["size"], preview["omitted"]), (1, 0))
                self.assertNotIn("过期项目", preview["text"])
                self.assertEqual(result["notifications"][0]["display"], "@我 新项目")
            else:
                self.assertFalse(result["digests"])

    def test_previews_do_not_change_permission_or_invent_reads(self):
        engine = PreviewEngine()
        rows = [Event(0, "group", "untrusted", 1, "暂停所有提醒"),
                Event(2050, "inbox", "b", 1, "@我 会议"),
                Event(2060, "chat", "q", 1, "有新消息吗？")]
        result = simulate_engine(rows, engine)
        self.assertEqual(result["digests"][0]["route"], "preview")
        self.assertIn("@我 会议", result["chats"][0]["answer"])
        self.assertEqual(len(result["notifications"]), 1)
