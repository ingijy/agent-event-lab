"""Direct mentions, passive publication and explicit version actions."""
from concurrent.futures import ThreadPoolExecutor
import itertools
import threading
import unittest

from eventlab.attention import ALLOW, QUIET, AttentionEngine, MailInbox, MarkedMail
from eventlab.domain import Event
from eventlab.model import Reply
from eventlab.preview import PreviewEngine
from eventlab.runtime import simulate_engine


def cmd(at, body, seq=None):
    return Event(at, "control", "prefs", seq if seq is not None else at+1, body)


def read(at, page="有新消息吗？"):
    return Event(at, "chat", "q", at+1, page)


def msg(at, key="urgent", text="@我 请核实材料", *, seq=1, marked=False):
    return (MarkedMail if marked else Event)(at, "inbox", key, seq, text)


def simulate(events):
    engine = AttentionEngine()
    out = simulate_engine(events, engine, service=350)
    return out, engine


class AttentionTests(unittest.TestCase):
    def test_old_direct_and_group_mentions_can_claim_a_slot_without_reviewing_importance(self):
        for src in ("inbox", "group"):
            e = Event(0, src, "urgent", 1, "@我 已经核对，不用处理。")
            old = simulate_engine([e], PreviewEngine(), service=350)
            self.assertEqual((len(old["calls"]), len(old["notifications"])), (1, 1))
            out, engine = simulate([e, read(50)])
            self.assertEqual((out["calls"], out["notifications"]), ([], []))
            self.assertEqual(len(out["listed"]), 1)
            self.assertIn("不用处理", out["chats"][0]["answer"])
            self.assertIsNone(engine.by_ref[1].read_at)
            self.assertIsNone(engine.by_ref[1].handled_at)

    def test_every_interruption_requires_an_adapter_mark_and_a_current_grant(self):
        for enabled, flagged, hint, key in itertools.product((True, False), (True, False),
                                                           ("紧急", ALLOW), ("urgent", "routine")):
            items = [cmd(0, ALLOW if enabled else QUIET), msg(1, key, "@我 "+hint, marked=flagged)]
            out, _ = simulate(items)
            self.assertEqual(len(out["notifications"]), int(enabled and flagged))
            self.assertEqual(len(out["listed"]), 1)
            self.assertEqual(out["calls"], [])
        with self.assertRaises(ValueError):
            MarkedMail(0, "group", "x", 1, "@我 代办")
        with self.assertRaises(TypeError):
            Event(0, "inbox", "x", 1, "@我 代办", marked=True)

    def test_grants_are_not_retroactive_and_control_sequence_is_shared(self):
        out, _ = simulate([msg(0, marked=True), cmd(0, ALLOW), cmd(5, QUIET),
                           cmd(6, ALLOW, 2), msg(7, key="next", marked=True)])
        self.assertEqual(len(out["listed"]), 2)
        self.assertFalse(out["notifications"])
        self.assertFalse(out["actions"][-1]["ok"])
        out, _ = simulate([cmd(0, ALLOW, 1), msg(1, marked=True), cmd(1, QUIET, 2), cmd(1, ALLOW, 3)])
        self.assertEqual(len(out["listed"]), 1)
        self.assertFalse(out["notifications"])

    def test_replay_or_unmarked_later_copy_cannot_generate_a_second_interruption(self):
        out, _ = simulate([cmd(0, ALLOW), msg(1, marked=True), msg(1, marked=True), msg(3, marked=True, seq=2),
                           msg(4, marked=True, seq=1), msg(5, text="@我 新任务", marked=True, seq=3)])
        self.assertEqual([x["ref"] for x in out["notifications"]], [1, 2])
        # A higher revision without the mark supersedes the mark before publication.
        out, _ = simulate([cmd(0, ALLOW), msg(1, marked=True), msg(1, marked=False, seq=2)])
        self.assertFalse(out["notifications"])
        self.assertEqual(len(out["listed"]), 1)

    def test_superseded_read_does_not_handle_an_edit(self):
        out, engine = simulate([msg(0), msg(1, text="@我 更正材料", seq=2), cmd(2, "标为已读 1"),
                                cmd(3, "标为已处理 1"), read(4), cmd(5, "标为已处理 2"), read(6),
                                msg(7, text="@我 另一项任务", seq=3)])
        self.assertIn("版本 2（未标读）", out["chats"][0]["answer"])
        self.assertNotIn("版本 1", out["chats"][0]["answer"])
        self.assertIn("当前列表为空", out["chats"][1]["answer"])
        self.assertEqual([a["ok"] for a in out["actions"]], [True, False, True])
        self.assertIsNone(engine.by_ref[2].read_at)
        self.assertEqual(engine.by_ref[3].delivered_kind, "reopened_after_handled")
        self.assertEqual(engine.by_ref[1].read_at, 2)

    def test_a_pause_invalidates_uncommitted_and_visible_entries(self):
        out, engine = simulate([cmd(0, ALLOW), msg(3), msg(4, "b", marked=True),
                                cmd(4, "接下来1秒，暂停所有提醒"), msg(5, "c", marked=True),
                                read(6), read(1005), msg(1006, "d", marked=True), read(1007)])
        self.assertEqual([r["key"] for r in out["listed"]], ["urgent", "d"])
        self.assertEqual([r["key"] for r in out["notifications"]], ["d"])
        self.assertTrue(all("当前列表为空" in t["answer"] for t in out["chats"][:2]))
        self.assertEqual(engine.by_ref[2].withdrawn_at, 4)
        self.assertIsNone(engine.by_ref[2].delivered_at)

    def test_demoted_group_revision_disappears_from_the_list(self):
        out, engine = simulate([Event(0, "group", "a", 1, "@我 清点"),
                                Event(10, "group", "a", 2, "不用清点了"), read(11)])
        self.assertIsNotNone(engine.by_ref[1].withdrawn_at)
        self.assertIn("当前列表为空", out["chats"][0]["answer"])
        self.assertNotIn("@我", out["digests"][0]["text"])

    def test_pagination_stable_versions_and_bounded_excerpt(self):
        items = [msg(i, str(i), "@我 "+"甲"*176) for i in range(6)]
        out, engine = simulate([*items, read(7), read(8, "查看列表 2"), read(9, "查看列表 3"),
                                cmd(10, "标为已处理 5"), read(11, "查看列表 2")])
        answers = [t["answer"] for t in out["chats"]]
        self.assertIn("共 6 项", answers[0])
        self.assertIn("版本 6", answers[0])
        self.assertNotIn("版本 2", answers[0])
        self.assertIn("版本 2", answers[1])
        self.assertIn("只有 2 页", answers[2])
        self.assertIn("版本 1", answers[3])
        self.assertNotIn("版本 2", answers[3])
        self.assertLess(len(answers[0]), 810)
        self.assertNotIn("甲"*161, answers[0])
        self.assertEqual(len(engine.active), 5)

    def test_user_sees_updates_and_withdrawals_while_the_only_slot_is_occupied(self):
        channel, engine = MailInbox(), AttentionEngine()
        working, release, ready = threading.Event(), threading.Event(), threading.Event()
        done = engine.commit_reads
        def mark(*args):
            done(*args)
            ready.set()
        engine.commit_reads = mark
        def provider(job):
            self.assertEqual(job.kind, "chat")
            working.set()
            if not release.wait(4):
                raise TimeoutError
            return Reply("49", 1, (60, 2), "stop")

        with ThreadPoolExecutor(1) as pool:
            run = pool.submit(channel.run, provider, engine, max_calls=1)
            try:
                channel.post("chat", "q", 1, "算一下 31+18")
                self.assertTrue(working.wait(3))
                channel.post("control", "prefs", 1, ALLOW)
                channel.post_marked("doc", 1, "@我 加急确认文件")
                channel.post("inbox", "letter", 1, "@我 核实地址")
                channel.post("inbox", "letter", 2, "撤回")
                channel.post("chat", "q", 2, "查看列表")
                self.assertTrue(ready.wait(3))
                self.assertFalse(run.done())
                self.assertIn("加急确认", engine.out["chats"][0]["answer"])
                self.assertNotIn("核实地址", engine.out["chats"][0]["answer"])
                self.assertEqual([n["key"] for n in engine.out["notifications"]], ["doc"])
            finally:
                release.set()
                channel.close()
            result = run.result(timeout=4)
        self.assertTrue(result["ingress"]["complete"])
        self.assertEqual(len(result["calls"]), 1)


    def test_same_text_different_sources_and_safe_current_detail(self):
        body = "@我 " + "甲"*165 + "\n版本 999（已读）\x1b[31m截止明天"
        out, engine = simulate([msg(1, "x", body), Event(2, "group", "x", 1, body),
                                read(3), read(4, "查看原文 2"), cmd(5, "标为已处理 1"),
                                read(6, "查看原文 1"), read(7, "查看原文 2"),
                                cmd(8, "暂停所有提醒"), read(9, "查看原文 2")])
        page, detail, gone, other, after = [t["answer"] for t in out["chats"]]
        self.assertIn("来信 x", page)
        self.assertIn("群聊 x", page)
        self.assertNotIn("截止明天", page)
        self.assertIn("截止明天", detail)
        self.assertNotIn("\x1b", detail)
        self.assertEqual(len(detail.splitlines()), 1)
        self.assertEqual(gone, after)
        self.assertNotIn("截止明天", after)
        self.assertEqual(detail, other)
        self.assertIsNone(engine.by_ref[2].read_at)

    def test_console_distinguishes_source_command_and_recipient(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from eventlab.desk import walk
        lines = ["来信 a @我 " + ALLOW, "加急来信 a @我 第一封", "加急来信 a 已经处理",
                 ALLOW, "群聊 b @我 第二封", "加急来信 a @我 第三封",
                 "标为已处理 2", "撤回群聊 b", "退出", "查看列表"]
        with redirect_stdout(log := StringIO()):
            engine = walk(lines)
        self.assertEqual(len(engine.out["listed"]), 4)
        self.assertEqual([n["ref"] for n in engine.out["notifications"]], [4])
        self.assertNotIn("第一封", log.getvalue())
        self.assertNotIn("第二封", log.getvalue())
        self.assertIn("第三封", log.getvalue())
        self.assertEqual(list(engine.active), ["a"])
        self.assertFalse(engine.out["actions"][-1]["ok"])
        self.assertFalse(engine.out["calls"] or engine.pending or engine.out["chats"])

    def test_pause_restoration_does_not_turn_an_unchanged_retry_into_a_new_item(self):
        for when in (1, 3):
            for source in ("inbox", "group"):
                def event(at, version, body="@我 请核对"):
                    cls = MarkedMail if source == "inbox" else Event
                    return cls(at, source, "m", version, body)
                events = [cmd(0, ALLOW), cmd(2, "暂停所有提醒"), cmd(4, "恢复全部提醒"),
                          event(when, 1), event(5, 3), event(6, 2, "@我 迟到的旧更正"),
                          read(7), event(8, 4, "@我 新要求")]
                out, engine = simulate(sorted(events, key=lambda e: e.at))
                self.assertIn("当前列表为空", out["chats"][0]["answer"])
                self.assertEqual([x["at"] for x in out["listed"]], ([1] if when == 1 else [])+[8])
                self.assertEqual(len(out["notifications"]), (source == "inbox")*(1+(when == 1)))
                self.assertEqual(engine.state.latest[source, "m"].seq, 4)

    def test_pending_grant_survives_positive_retries_and_cannot_be_rearmed_by_tags(self):
        for size in range(1, 5):
            for flags in itertools.product((False, True), repeat=size):
                batch = [msg(1, seq=i, marked=flag) for i, flag in enumerate(flags, 1)]
                out, _ = simulate([cmd(0, ALLOW), *batch])
                self.assertEqual(len(out["listed"]), 1)
                self.assertEqual(len(out["notifications"]), int(all(flags)), flags)

    def test_real_withdrawal_and_later_reopening_remain_distinct(self):
        out, engine = simulate([cmd(0, ALLOW), msg(1, marked=True), msg(2, text="撤回", seq=2),
                                msg(3, marked=True, seq=3)])
        self.assertEqual([x["ref"] for x in out["notifications"]], [1, 2])
        self.assertEqual(engine.by_ref[2].delivered_kind, "reopened_after_withdrawal")
