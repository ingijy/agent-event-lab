"""What a caller really sees. Test both APIs through the installed session."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from eventlab.ingress import LiveInbox
from eventlab.replay import check, save, snapshot, verify
from eventlab.session import Session, load_script


def mail(key, rev, body):
    return ("inbox", key, rev, "@我 " + body)


def ask(rev, text):
    return ("chat", "me", rev, text)


OLD = mail("batch", 1, "海盐样本，请交到玉杉亭。")
NEW = mail("batch", 2, "已改用梧桐木板，交到粉砂桥。")
OTHER = mail("another", 1, "海盐备用件到青穗厅。")
FIND = ask(1, "查来信 海盐")
FOLLOW = "刚才那封有更新吗？"
OFF = ("control", "me", 1, "暂停所有提醒")
ON = ("control", "me", 2, "恢复全部提醒")


class Port(LiveInbox):
    """Each batch is released only after the previous scheduler pass completes."""
    now = 0

    def __init__(self, *stages):
        super().__init__()
        self.todo = list(stages)
        self.advance()

    def clock(self):
        return self.now

    def advance(self):
        for row in self.todo.pop(0):
            self.post(*row, timeout=0)
        if not self.todo:
            self.close()

    def pause(self, active, deadline):
        if active:
            raise AssertionError("No model")
        if self.todo:
            self.advance()
        elif deadline is not None:
            if deadline <= self.now:
                raise AssertionError("No progress")
            self.now = deadline


class FindCurrent(TestCase):
    def run_mail(self, *stages, method="rule_first"):
        output = []
        session = Session(Port(*stages), method, capture=True, receiver=lambda m: output.append(m) is None)
        result = session.run(None, max_calls=0)
        self.assertEqual(result["received"], sum(map(len, stages)))
        self.assertEqual(result["visible"], len(output))
        self.assertEqual(result["calls"], 0)
        self.assertEqual(result, verify(*snapshot(session)))
        self.pushes = [m.text for m in output if m.kind == "push"]
        self.session = session
        return [m.text for m in output if m.kind == "answer"]

    def test_current_follow_is_an_explicit_single_letter_question(self):
        from eventlab.lookup import CHOOSE
        from eventlab.recovery import RecoveryState
        for q in ("刚查的那封现在怎样", "我刚才点开的那封现在改成什么了？",
                  "刚刚我查过的那封信有更新了？", "刚才看的那条来信有变化吗？",
                  "请问，刚才那封来信还有更新没", "我刚查的那封有什么变动吗？",
                  "把我刚看的那封信的原文再念给我听吧", "刚才那封信还有效吗？"):
            with self.subTest(question=q):
                a, b, c = self.run_mail([ask(1, q)], [OLD, ask(2, FIND[3])],
                                       [NEW, OTHER, ask(3, q)])
                self.assertEqual(a, CHOOSE)
                self.assertIn(OLD[3], b)
                self.assertIn(NEW[3], c)
                self.assertNotIn(OTHER[3], c)
        for q in ("我刚打开的那份怎么样？", "刚才看的那条怎么样？", "刚问的事情怎么样？",
                  "我刚查的那封信有更新了。", "他刚查的那封信有更新了吗？",
                  "上一封邮件的正文别展开只说有几段？", "上一封邮件的正文不要显示只报字数是多少？",
                  "帮我转发刚读的那封信", "我上次查的那封信怎么样了？", "把刚查的那封翻译成英文。",
                  "我刚才点开的那份展板上写了什么", "刚才那封更新了吗？别显示原文"):
            with self.subTest(question=q):
                self.assertIsNone(RecoveryState().intent(q))

    def test_statements_cannot_consume_an_update_or_feed_the_model(self):
        from eventlab.model import Reply
        requests, notes = [], []

        def fake(job):
            requests.append(job.messages())
            return Reply("普通对话")

        # New mail still has its own alert path. These assertions are about
        # the answers, prompt payload and which revision was acknowledged.
        q = "我刚查的那封信有更新了。"

        class Turns(Port):
            def pause(self, active, deadline):
                if active:
                    return LiveInbox.pause(self, active, deadline)
                super().pause(active, deadline)

        def receive(n):
            notes.append(n)
            return True

        box = Turns([OLD, FIND], [NEW, ask(2, q)], [ask(3, "刚查的那封现在怎样")])
        result = Session(box, receiver=receive).run(fake, max_calls=1)
        self.assertEqual(result["received"], 5)
        self.assertEqual(len(requests), 1)
        self.assertIn(q, str(requests))
        self.assertNotIn("粉砂桥", str(requests))
        self.assertNotIn("玉杉亭", str(requests))
        _, b, c = [m.text for m in notes if m.kind == "answer"]
        self.assertEqual(b, "普通对话")
        self.assertIn("已有更新", c)
        self.assertIn(NEW[3], c)

    def test_help_does_not_silently_choose_a_letter(self):
        from eventlab.lookup import CHOOSE, SEARCH_HELP
        for q in ("查来信 怎么用？", "查来信 如何使用", "查来信 帮助", "回查来信 怎么操作"):
            with self.subTest(q=q):
                extra = mail("tools", 1, "帮助 怎样操作 怎么用 如何使用 怎么操作")
                a, b, c = self.run_mail([OLD, FIND], [extra, ask(2, q)], [NEW, ask(3, FOLLOW)])
                self.assertIn(OLD[3], a)
                self.assertEqual(b, SEARCH_HELP)
                self.assertEqual(c, CHOOSE)

    def test_one_long_original_then_revision_not_latest_matching_other(self):
        body = "礼盒" * 710 + "海盐样本，交到玉杉亭。"
        first = mail("batch", 1, body)
        for method in ("rule_first", "focus"):
            a, b, c = self.run_mail([first, FIND], [NEW, OTHER, first, ask(2, FOLLOW)],
                                    [ask(3, "更新的原文是什么")], method=method)
            self.assertIn(body, a)
            self.assertIn("已有更新", b)
            self.assertIn("暂未更新", c)
            for text in (b, c):
                self.assertIn(NEW[3], text)
                self.assertNotIn("青穗厅", text)
            self.assertNotIn("玉杉亭", str(self.pushes))
            self.assertNotIn("粉砂桥", str(self.pushes))

    def test_list_does_not_count_as_selection_and_can_page(self):
        rows = [mail(f"m{i}", 1, "同文" * 50 + "木刻印章") for i in range(6)]
        a, b, c, d, e = self.run_mail(
            [*rows, ask(1, "查来信 印章")], [ask(2, FOLLOW)],
            [ask(3, "查来信 印章 第2页")], [ask(4, "回查来信 R1")],
            [mail("m0", 2, "新版改为纸袋"), ask(5, FOLLOW)])
        self.assertIn("匹配 6 封", a)
        self.assertEqual(a.count("木刻印章"), 5)
        self.assertIn("选择", a)
        self.assertNotIn("木刻印章", b)
        self.assertIn("R1「", c)
        self.assertNotIn("R2「", c)
        self.assertIn(rows[0][3], d)
        self.assertIn("新版改为纸袋", e)

    def test_current_direct_bodies_only_even_if_the_query_is_a_common_word(self):
        a, b, c = self.run_mail(
            [("group", "g", 1, "@我 海盐联络别人"), ("inbox", "j", 1, "海盐非本人"),
             OLD, NEW, OLD, FIND], [ask(2, "回查来信 梧桐")],
            [("inbox", "batch", 3, "@其他人 新联络点"), OTHER, ask(3, FOLLOW)])
        self.assertIn("未找到", a)
        self.assertIn(NEW[3], b)
        self.assertIn("失效", c)
        self.assertNotIn("新联络点", c)
        self.assertNotIn("青穗厅", c)

    def test_follow_cannot_rebind_after_mute_miss_or_withdrawal(self):
        _, b, c, _, d, _, e, f = self.run_mail(
            [OLD, FIND], [OFF, ask(2, "查来信 海盐"), ON], [ask(3, FOLLOW)],
            [ask(4, "回查来信 R1")], [ask(5, "查来信 白纸")],
            [ask(6, "回查来信 海盐")],
            [("inbox", "batch", 2, "撤回"), OTHER, ask(7, FOLLOW)], [NEW, ask(8, FOLLOW)])
        self.assertIn("不允许", b)
        self.assertIn("还没有确认", c)
        self.assertIn("未找到", d)
        self.assertIn("撤回", e)
        self.assertIn("还没有确认", f)
        self.assertNotIn("青穗厅", str((b, c, d, e, f)))

    def test_follow_after_card_read_matches_its_key_and_original_number_expires(self):
        a, b, c = self.run_mail([OLD, ask(1, "上一封来信的原文是什么？")],
                                [NEW, OTHER, ask(2, FOLLOW)], [ask(3, "回查来信 R1")])
        self.assertIn(OLD[3], a)
        self.assertIn(NEW[3], b)
        self.assertIn("没有可核对", c)

    def test_same_millisecond_queued_follow_never_inherits_unconfirmed_selection(self):
        for method in ("rule_first", "focus"):
            for pad in (0, 5, 6, 7, 14, 22):
                with self.subTest(method=method, pad=pad):
                    noise = [("group", f"n{i}", 1, "普通简报") for i in range(pad)]
                    a, b = self.run_mail([*noise, OLD, FIND, ask(2, FOLLOW)], method=method)
                    self.assertIn("玉杉亭", a)
                    self.assertIn("还没有确认", b)
                    self.assertNotIn("玉杉亭", b)

    def test_capture_keeps_conflict_and_suppressed_retry_but_script_stays_strict(self):
        a, b, c, d, e = self.run_mail(
            [OLD, FIND], [mail("batch", 1, "竹席送新地点"), OLD, ask(2, FOLLOW)],
            [ask(3, "查来信 竹席"), ask(3, "查来信 竹席")],
            [ask(4, "查来信 海盐")], [NEW, ask(5, "查来信 梧桐")])
        self.assertIn("玉杉亭", a)
        for text in (b, c, d):
            self.assertIn("冲突", text)
            self.assertNotIn("玉杉亭", text)
            self.assertNotIn("新地点", text)
        self.assertIn(NEW[3], e)
        self.assertEqual(self.session.summary()["retried_personal"], 1)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "录制"
            key = save(self.session, path)
            self.assertEqual(check(path, key)[0], self.session.summary())
            with self.assertRaises(ValueError):
                load_script(path / "events.jsonl")

    def test_unresolved_collision_does_not_auto_select_single_readable_candidate(self):
        a, b, c = self.run_mail([OLD, mail("batch", 1, "名单变更"), OTHER, FIND],
                                [ask(2, FOLLOW)], [ask(3, "回查来信 R2")])
        self.assertIn("冲突", a)
        self.assertIn("选择", a)
        self.assertNotIn("玉杉亭", a)
        self.assertIn("还没有确认", b)
        self.assertIn(OTHER[3], c)

    def test_mistyped_reference_is_not_implicitly_a_keyword(self):
        for term in ("R01", "R0", "r-1", "R1234567891", "00"):
            with self.subTest(term=term):
                a, b, c = self.run_mail([mail("y", 1, f"试剂 {term}"), ask(1, f"回查来信 {term}")],
                                        [ask(2, FOLLOW)], [ask(3, f"查来信 {term}")])
                self.assertNotIn("试剂", a)
                self.assertIn("还没有确认", b)
                self.assertIn("试剂", c)

    def test_hidden_marks_are_marked_and_escaped_instead_of_rewriting_codes(self):
        hidden = mail("batch", 2, "刻度盘标签 K\u200b8\n备注 \\n")
        rows = self.run_mail([OLD, FIND], [hidden, ask(2, FOLLOW)],
                             [ask(3, "查来信 刻度盘")], [ask(4, "回查来信 R2")])
        for line in rows[1:]:
            self.assertTrue(line.isprintable())
            self.assertIn("转义", line)
            self.assertIn(r"K\u200b8\n备注 \\n", line)
            self.assertNotIn("K 8", line)
        self.assertFalse(self.pushes)

    def test_unconfirmed_receipt_has_no_subject_to_follow(self):
        box = Port([OLD, FIND])
        seen = []
        def refuse(note):
            seen.append(note)
            return note.kind != "answer"
        session = Session(box, receiver=refuse)
        with self.assertRaises(OSError):
            session.run(None, max_calls=0)
        self.assertEqual(session.summary()["answers"], 0)
        self.assertEqual(sum(m.kind == "answer" for m in seen), 1)
        self.assertEqual(session.state._chosen, {})

    def test_quotes_and_another_task_never_open_the_inbox(self):
        state = Session(Port([OLD])).state
        for question in ("翻译“查来信 海盐”", "他问刚才那封有更新吗？", "他说查来信 海盐",
                         "帮我转发刚才那封", "「更新的原文是什么」"):
            self.assertIsNone(state.intent(question))
