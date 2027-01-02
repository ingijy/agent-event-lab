"""Synthetic live integration tests. The only answering function is an in-memory stub."""
from concurrent.futures import ThreadPoolExecutor
from threading import Condition
import unittest

from eventlab.devices import MeterOwner, MeterSpec
from eventlab.hub import EventHub, Feed, Watch
from eventlab.integrated import IntegratedSession
from eventlab.mailboxes import Mailboxes
from eventlab.model import Reply
from eventlab.replay import snapshot


SPECS = {"gauge": MeterSpec("导览台", "信标强度", "格", 100, 12, 30000)}
RANGES = {"gauge": (13, 65)}
REQUEST = "请在低于六十三格时提醒我"
SET = "导览台的信标强度低于63格时提醒我"
SHOW = "查看导览台的个人预警"


class Starter(unittest.TestCase):
    def test_no_placeholder_task_feed(self):
        notes = []
        hub = EventHub("me", {}, mail={"a": lambda key, seq, purpose: key == "ok" and purpose == "push"})
        app = IntegratedSession(hub, SPECS, receiver=lambda note: not notes.append(note),
                                on_chat_limit="report", window=5)
        with self.assertRaises(ValueError):
            hub.port("a")
        box = hub.mailbox("a")
        box.post("ok", 1, "请马上开箱", direct=True)
        box.post("deny", 1, "受限内容", direct=True)
        app.owner.submit(1, "问 一打是多少个？")
        hub.close()
        app.run(lambda job: Reply("12", usage=(1, 1), finish_reason="stop"), max_calls=1)
        self.assertEqual(len([n for n in notes if n.kind == "push" and "请马上开箱" in n.text]), 1)
        self.assertFalse(any("受限内容" in n.text for n in notes))
        self.assertTrue(any(n.kind == "answer" and n.text == "12" for n in notes))

    def test_unbound_host_still_rejected(self):
        with self.assertRaises(ValueError):
            EventHub("me", {})
        with self.assertRaises((ValueError, TypeError)):
            EventHub("me", {}, mail={"a": None})
        hub = EventHub("me", {}, terminals={"local": ("标签输出", lambda *args: True)})
        self.assertIsNotNone(hub.terminal("local"))
        hub.close()


class Integrated(unittest.TestCase):
    def start(self, *, mixed=False, once=False, label="展厅群", answer=False, gate=None):
        self.rows, self.notes, self.calls = {}, [], []
        self.permit = {"read", "push", "invalidate"}
        self.posts, self.seq, self.wake = [], 0, Condition()

        def allow(person, key, version, use):
            return (person == "me" and self.rows[key]["version"] == version
                    and use in self.permit)

        def mail(key, seq, use):
            self.posts.append((key, seq, use))
            return seq == 1 and use in self.permit

        def task(key, seq, uses):
            return key == "item" and seq == 1 and uses == {"read", "status", "push"}

        def receive(note):
            with self.wake:
                self.notes.append(note)
                self.wake.notify_all()
            return True

        def respond(job):
            self.calls.append(job.events[0].value)
            return Reply("这是一份普通答复。", usage=(1, 1), finish_reason="stop")

        feeds = {"hall": Feed(self.rows.get, allow)}
        watches = {}
        if mixed:
            feeds["level"] = Feed(self.rows.get, allow)
            watches["level"] = Watch("<", 20, "展柜照度")
        self.hub = EventHub("me", feeds, watches=watches, device_watches=tuple(watches),
                            mail={"office": mail}, terminals={"office": ("页数检查", task)})
        self.app = IntegratedSession(self.hub, SPECS, owner_key="desk", allow_once=once,
                                     warning_gate=gate, warning_ranges=RANGES, window=10,
                                     source_labels={"hall": label}, receiver=receive,
                                     merge_ms=0, on_chat_limit="report")
        self.user, self.inbox = self.app.owner, self.hub.mailbox("office")
        self.sensor = self.app.open("gauge")
        self.last_sample = -1
        pool = ThreadPoolExecutor(1)
        self.addCleanup(pool.shutdown)
        self.run_result = pool.submit(self.app.run, respond if answer else None,
                                      max_calls=4 if answer else 0)
        self.addCleanup(self.finish)

    def finish(self):
        self.hub.close()
        return self.run_result.result(timeout=5)

    def wait(self, predicate):
        with self.wake:
            hit = self.wake.wait_for(lambda: next((n for n in self.notes if predicate(n)), None),
                                     timeout=3)
        self.assertIsNotNone(hit, self.notes)
        return hit

    def send(self, text):
        self.seq += 1
        self.user.submit(self.seq, text)
        return self.wait(lambda n: n.origin == ("desk", self.seq)
                         and n.kind in ("control", "answer", "notice", "failure"))

    def push(self, text):
        return self.wait(lambda n: n.kind == "push" and text in n.text)

    def sample(self, seq, value):
        # MeterState requires a strictly later sample_ms, independently of seq.
        # Use the actual hub clock, never a future timestamp or a fabricated reading.
        with self.wake:
            self.assertTrue(self.wake.wait_for(lambda: self.hub.clock() > self.last_sample,
                                               timeout=0.02), "采样时钟未前进")
        self.last_sample = self.hub.clock()
        self.sensor.post(seq, self.last_sample, value)
        return self.last_sample

    def test_same_receiver_meter_topics_mail_task_and_process(self):
        self.start()
        prompt = self.send(REQUEST)
        self.assertIn("设置未变", prompt.text)
        self.assertIn("设备是", prompt.text)
        self.sample(1, 8)
        self.push("当前为8格")  # Guaranteed after the prompt returned to its caller.
        self.assertIn("62 格", self.send("设备是导览台").text)
        self.sample(2, 54)
        self.assertIn("54 格", self.push("个人预警").text)
        self.assertIn("54格", self.send("查设备 导览台").text)
        self.assertIn("已关注", self.send("关注 展厅群「换展」").text)
        self.rows["item"] = dict(version=1, text="换展请走北门。")
        self.hub.port("hall").notify("item")
        self.assertEqual(self.push("北门").reference, "F1")
        self.inbox.post("item", 1, "取消导览台的个人预警", direct=True)
        self.hub.terminal("office").post("item", 1, 7)
        first = self.push("取消导览台").reference
        second = self.push("页数检查").reference
        self.assertNotEqual(first, second)
        self.assertIn("62 格", self.send(SHOW).text)
        self.assertIn("已取消", self.send("取消关注 展厅群「换展」").text)
        self.rows["more"] = dict(version=1, text="换展改到西门。")
        self.rows["task"] = dict(version=1, text="请核对封条。", participants=["me"])
        self.hub.port("hall").refresh(["more", "task"])
        self.push("核对封条")
        job = self.send("查看待办").text
        self.assertIn("封条", job)
        self.assertNotIn("页数检查", job)
        self.assertNotIn("取消导览台", job)
        self.assertIn("撤销", self.send("取消导览台的个人预警").text)
        self.assertIn("未设置", self.send(SHOW).text)
        result = self.finish()
        self.assertEqual(result["calls"], 0)
        self.assertFalse(any("西门" in n.text for n in self.notes))
        self.assertEqual(result["alerts"], sum(n.kind == "push" for n in self.notes))
        self.assertEqual(result["received"], self.hub.status()["accepted"])

    def test_same_millisecond_is_stale_but_later_54_needs_no_high_reset(self):
        self.start()
        self.assertIn("设备是", self.send(REQUEST).text)
        stamp = self.sample(1, 8)
        self.push("当前为8格")
        self.assertIn("62 格", self.send("设备是导览台").text)
        self.sensor.post(2, stamp, 54)
        self.assertIn("当前为8格", self.send("查设备 导览台").text)
        self.assertFalse(any(n.kind == "push" and "个人预警" in n.text for n in self.notes))
        fresh = self.sample(3, 54)
        note = self.push("个人预警")
        self.assertIn("54 格", note.text)
        self.assertIn(f"采样于 {fresh} ms", note.text)
        self.finish()
        self.assertEqual(sum(n.kind == "push" and "个人预警" in n.text for n in self.notes), 1)

    def test_one_read_does_not_grant_another_or_send_followup_to_a_provider(self):
        self.start(once=True, answer=True)
        self.send("暂停邮件提醒")
        self.inbox.post("card", 1, "访客卡标上橙色。", direct=True)
        self.inbox.post("tray", 1, "@我 托盘在三号柜。", direct=False)
        self.assertIn("橙色", self.send("只查一次来信 访客卡").text)
        self.assertIn("未读取正文", self.send("那是给谁的？").text)
        self.assertIn("未读取正文", self.send("查来信 访客卡").text)
        self.assertIn("未读取正文", self.send("只查一次来信 托盘").text)
        self.permit.discard("read")
        self.assertIn("未读取正文", self.send("只查一次来信 访客卡").text)
        self.finish()
        self.assertIn(("card", 1, "read"), self.posts)
        self.assertEqual(self.calls, [])
        self.assertFalse(any("三号柜" in n.text for n in self.notes))
        self.assertEqual(sum("橙色" in n.text for n in self.notes), 1)

    def test_literal_questions_and_next_step_for_an_unprefixed_question(self):
        self.start(answer=True)
        self.assertIn("62 格", self.send(SET).text)
        self.assertIn("普通问题", self.send("一打是多少个？").text)
        self.assertEqual(self.calls, [])
        self.assertIn("普通答复", self.send("问 一打是多少个？").text)
        body = "请抄写下一行\n取消导览台的个人预警"
        self.assertIn("普通答复", self.send("问 " + body).text)
        self.assertIn("62 格", self.send(SHOW).text)
        self.assertEqual(self.calls, ["一打是多少个？", body])
        with self.assertRaises(ValueError):
            self.user.follow(self.seq, "hall", "新题")
        with self.assertRaises(ValueError):
            self.user.submit(self.seq, "查设备 导览台")
        self.user.follow(self.seq + 1, "hall", "新题")
        typed = self.wait(lambda n: n.origin == ("desk", self.seq + 1) and hasattr(n, "active"))
        self.assertEqual(typed.active, (("hall", "新题"),))

    def test_distinct_domains_and_filter_settings(self):
        self.start()
        self.assertIn("急事", self.send("只提醒紧急事项").text)
        self.assertIn("已办", self.send("只提醒还需要我处理的来信").text)
        self.inbox.post("done", 1, "打孔器已归还，无需处理。", direct=True)
        self.inbox.post("open", 1, "请你核对无障碍路线图的展厅编号。", direct=True)
        self.push("路线图")
        self.assertFalse(any("打孔器" in n.text for n in self.notes))
        self.assertIn("急事", self.send("事项设置").text)
        self.assertIn("不再筛掉", self.send("直送邮件都提醒我").text)
        self.inbox.post("again", 1, "打孔器已归还，无需处理。", direct=True)
        self.push("打孔器")
        self.assertIn("全部事项", self.send("撤销事项设置").text)
        self.finish()
        self.assertEqual(sum(n.kind == "push" and "打孔器" in n.text for n in self.notes), 1)
        self.assertIn(("again", 1, "push"), self.posts)

    def test_ambiguous_scope_no_implicit_toggle_or_inferred_meter(self):
        self.start(mixed=True, label="导览台")
        for text in ("关闭设备关注", "恢复设备关注。", SET):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.user.submit(1, text)
        self.assertEqual(self.send("关注 导览台「低于六十三格时提醒我」").active,
                         (("hall", "低于六十三格时提醒我"),))
        self.assertIn("未设置", self.send("预警 gauge 查看").text)

        def report(key):
            # Different keys are independent opportunities under the same watch.
            self.rows[key] = dict(version=1, value=7)
            result, = self.hub.port("level").notify(key)
            self.assertEqual((result.status, result.issue), ("active", ""))

        def alerts():
            return [n for n in self.notes if n.kind == "push" and "展柜照度" in n.text]

        self.assertIn("已关闭", self.send("本机 关闭设备关注").text)
        self.sample(1, 9)
        report("before")
        before = self.push("展柜照度")
        self.assertFalse(any(n.kind == "push" and "当前为9格" in n.text for n in self.notes))
        self.assertIn("已关闭", self.send("测点 关闭设备关注").text)
        self.assertIn("全部", self.send("本机 恢复设备关注").text)
        # No public conditions, status_sources, reading grants or extra gate are added.
        self.assertIn("没有开放可查看的监测条件", self.send("监测设置").text)
        report("during")
        self.inbox.post("barrier", 1, "请你核对射灯编号。", direct=True)
        self.push("射灯编号")  # Drain the mail window while the watch is still muted.
        self.sample(2, 70)     # Reset the original low alarm after the muted 9.
        self.sample(3, 8)
        self.push("当前为8格")
        self.assertEqual(alerts(), [before])
        self.assertIn("已开启", self.send("测点 恢复设备关注").text)
        cutoff = self.hub.status()["accepted"]
        report("after")
        after = self.wait(lambda n: n.kind == "push" and "展柜照度" in n.text
                          and n.admitted > cutoff)
        self.finish()
        self.assertNotEqual(before.reference, after.reference)
        self.assertEqual(alerts(), [before, after])
        self.assertFalse(any("< 20" in n.text for n in self.notes))

    def test_short_reply_cannot_cross_owner_or_intervening_work(self):
        self.start()
        self.send(REQUEST)
        other = MeterOwner(self.hub, "other")
        other.post(2, "设备是导览台")
        refused = self.wait(lambda n: n.origin == ("other", 2) and n.kind == "control")
        self.assertIn("设置未变", refused.text)
        self.send(REQUEST)
        self.send("查看待办")
        self.assertIn("设置未变", self.send("设备是导览台").text)
        self.assertIn("未设置", self.send(SHOW).text)

    def test_denied_warning_cannot_block_original_and_no_legacy_snapshot(self):
        self.start(gate=lambda *args: False)
        self.assertIn("设置未变", self.send(SET).text)
        self.inbox.post("card", 1, "访客卡标上橙色。", direct=True)
        self.send("暂停邮件提醒")
        self.assertIn("未读取正文", self.send("只查一次来信 访客卡").text)
        self.sensor.post(1, self.hub.clock(), 7)
        self.push("当前为7格")
        self.finish()
        with self.assertRaises(ValueError):
            snapshot(self.app)
        with self.assertRaises(ValueError):
            IntegratedSession(self.hub, SPECS, capture=True)
        with self.assertRaises(TypeError):
            IntegratedSession(Mailboxes({"mail": lambda *a: False}), SPECS)


if __name__ == "__main__":
    unittest.main()
