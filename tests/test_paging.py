import re
import unittest

from eventlab.attention import AttentionEngine
from eventlab.domain import Event
from eventlab.runtime import simulate_engine


def mail(i, t=0, seq=1, text="@我 核对文件"):
    return Event(t, "inbox", f"m{i}", seq, text)


def read(t, text):
    return Event(t, "chat", "q", t, text)


def refs(answer):
    return [int(x) for x in re.findall(r"^版本 ([0-9]+)（", answer, re.M)]


def trace(delta, *, after="查看更早 5"):
    engine = AttentionEngine()
    events = [*[mail(i) for i in range(1, 9)], read(1, "查看列表"), *delta, read(3, after)]
    out = simulate_engine(events, engine)
    return [refs(t["answer"]) for t in out["chats"]], engine


class PagingTests(unittest.TestCase):
    def test_position_loses_an_unrelated_active_item(self):
        rows, engine = trace([mail(8, 2, 2, "撤回")], after="查看列表 2")
        self.assertEqual(rows, [[8, 7, 6, 5], [3, 2, 1]])
        self.assertIn("m4", engine.active)
        self.assertEqual(trace([mail(9, 2)], after="查看列表 2")[0][1], [5, 4, 3, 2])

    def test_anchor_may_be_removed_and_its_previous_version_hides_no_other_item(self):
        for change in (mail(8, 2, 2, "撤回"), mail(5, 2, 2, "撤回"), mail(9, 2),
                       Event(2, "control", "prefs", 1, "标为已处理 5")):
            rows, engine = trace([change])
            self.assertEqual(rows, [[8, 7, 6, 5], [4, 3, 2, 1]])
            self.assertEqual(engine.out["calls"], [])
            self.assertTrue(all(r.read_at is None for r in engine.by_ref.values()))

    def test_check_each_current_version_at_reply_time_and_never_copy_a_changed_body(self):
        rows, engine = trace([mail(1, 2, 2, "撤回"), mail(2, 2, 2, "@我 现在改了"),
                              Event(2, "control", "prefs", 1, "标为已处理 3"), mail(10, 2)])
        self.assertEqual(rows[1], [4])
        self.assertIn("现在改了", engine.page(1))
        self.assertNotIn("现在改了", engine.out["chats"][-1]["answer"])
        self.assertEqual(trace([Event(2, "control", "prefs", 1, "暂停所有提醒")])[0][1], [])
        self.assertEqual(trace([], after="查看更早 9000")[0][1], [])

    def test_the_continuation_hint_and_original_page_can_coexist(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from eventlab.desk import walk
        with redirect_stdout(log := StringIO()):
            engine = walk([*[f"来信 m{i} @我 核对" for i in range(9)],
                           "查看列表", "撤回来信 m5", "查看更早 6", "查看更早 2"])
        self.assertEqual([refs(x["answer"]) for x in engine.out["chats"]],
                         [[9, 8, 7, 6], [5, 4, 3, 2], [1]])
        self.assertIn("查看更早 6", log.getvalue())
        self.assertIn("查看更早 2", log.getvalue())
        self.assertFalse(engine.out["calls"])
