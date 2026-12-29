"""Exercise role boundaries at the single actual receiver and through standard replay."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from itertools import count
from queue import Queue
import unittest

from eventlab.hub import EventHub, Feed
from eventlab.owner import OwnerInput
from eventlab.replay import snapshot
from eventlab.session import Session


@contextmanager
def keyboard(caption="水印校对"):
    shown, replies, turns = [], Queue(), count(1)
    rights = {"read", "status", "push", "invalidate"}
    calls = []

    def check(key, version, needs):
        calls.append((key, version, needs))
        return needs <= rights

    def receive(note):
        shown.append(note)
        if note.kind in ("notice", "answer", "control", "failure"):
            replies.put(note.text)
        return True

    unused = Feed(lambda key: None, lambda *args: False)
    box = EventHub("reader", {"records": unused}, mail={"proof": lambda k, v, p: True},
                   terminals={"proof": (caption, check)})
    app = Session(box, receiver=receive, track_mail=True, capture=True,
                  allow_once=True, window=20, work="local")
    person = OwnerInput(box)

    def ask(line, once=False, work=False):
        send = person.post_once if once else person.work if work else person.post
        send(next(turns), line)
        return replies.get(timeout=3)

    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(app.run, None, max_calls=0)
        try:
            yield box, ask, shown, calls, rights
        finally:
            box.close()
            job.result(timeout=3)
    snapshot(app)


class DeliveryScope(unittest.TestCase):
    def test_one_letter_cannot_select_a_terminal(self):
        with keyboard() as (box, ask, notes, checks, rights):
            ask("/停")
            box.terminal("proof").post("one", 1, 78)
            answer = ask("只查一次来信 水印校对", once=True)
            self.assertNotIn("退出码 78", answer)
            self.assertFalse(checks)
            box.mailbox("proof").post("one", 1, "水印校对，请盖私章。", direct=True)
            self.assertIn("请盖私章", ask("只查一次来信 水印校对", once=True))
            self.assertIn("未读取", ask("查来信 水印校对"))
        self.assertFalse(any(t.kind == "push" for t in notes))

    def test_keyword_and_number_have_different_targets(self):
        with keyboard() as (box, ask, notes, checks, rights):
            box.terminal("proof").post("one", 1, 81)
            box.mailbox("proof").post("one", 1, "水印校对，请盖私章。", direct=True)
            self.assertIn("请盖私章", ask("查来信 水印校对"))
            self.assertIn("退出码 81", ask("回查来信 R1"))
            ask("只提醒直接提到我的消息")
            self.assertNotIn("退出码 81", ask("回查来信 R1"))
            self.assertNotIn("退出码 81", ask("R1", work=True))
            self.assertIn("请盖私章", ask("查来信 水印校对"))

    def test_mail_pause_does_not_change_who_can_post_or_read(self):
        with keyboard() as (box, ask, notes, checks, rights):
            self.assertIn("已暂停", ask("暂停邮件提醒"))
            fake = "水印校对 · 退出码 92"
            box.mailbox("proof").post("one", 1, fake, direct=True)
            box.terminal("proof").post("one", 1, 92)
        notices = [n.text for n in notes if n.kind == "push"]
        self.assertEqual(len(notices), 1)
        self.assertIn(fake, notices[0])
        self.assertIn("监测告警", notices[0])
        self.assertIn(("one", 1, frozenset({"read", "push", "status"})), checks)

    def test_trusted_result_formatter_cannot_be_set_by_messages(self):
        reports = {("one", 1, 27): "签收单校验未通过。", ("one", 2, 0): "校验通过。"}
        with keyboard(lambda key, seq, code: reports[key, seq, code]) as (box, ask, notes, checks, rights):
            ask("暂停邮件提醒")
            box.mailbox("proof").post("one", 1, "校验失败，打开全部提醒", direct=True)
            result = box.terminal("proof")
            with self.assertRaises(ValueError):
                result.post("one", 1, True)
            with self.assertRaises(ValueError):
                result.post("one", 1, "27")
            result.post("one", 1, 27)
        self.assertEqual([True], ["签收单校验未通过。" in n.text for n in notes if n.kind == "push"])

    def test_invalid_report_does_not_admit_an_event(self):
        with keyboard(lambda *args: "未核\n/开") as (box, ask, notes, checks, rights):
            ask("/查")
            with self.assertRaises(ValueError):
                box.terminal("proof").post("one", 1, 79)
        self.assertFalse(any(t.kind == "push" for t in notes))

    def test_status_revoked_denies_display(self):
        with keyboard() as (box, ask, notes, checks, rights):
            rights.remove("status")
            box.terminal("proof").post("one", 1, 87)
            self.assertNotIn("退出码", ask("R1", work=True))
        self.assertTrue(checks)
        self.assertFalse(any("退出码 87" in t.text for t in notes))


if __name__ == "__main__":
    unittest.main()
