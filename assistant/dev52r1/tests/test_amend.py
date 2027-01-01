"""Ordinary revision, clarification and unrelated follow-ups on the actual queue."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest

from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.session import OwnerInput, Session


class AmendTests(unittest.TestCase):
    def send(self, *lines, after=None):
        box, requests, written = LiveInbox(), [], []
        owner = OwnerInput(box)
        for i, text in enumerate(lines, 1):
            owner.post(i, text)
        pending = [after] if after is not None else []
        if not pending:
            box.close()

        def receive(n):
            written.append(n)
            if pending and n.kind != "chat" and n.admitted >= len(lines):
                self.assertEqual(n.label, "待确认")
                self.assertIn("确认提问", n.text)
                owner.post(len(lines) + 1, pending.pop())
                box.close()
            return True

        def answer(job):
            e, = job.events
            requests.append((e.seq, e.value))
            return Reply(f"答复 {e.seq}", usage=(2, 1), finish_reason="stop")

        app = Session(box, receiver=receive)
        result = app.run(answer)
        self.assertEqual(len(written), result["visible"])
        return requests, written, result.get("superseded", 0)

    def test_cancellation_is_a_targeted_act_not_a_substring(self):
        for first, second in (
                ("慢算 15 * 8", "不用算了，上一题取消吧。"),
                ("给海报写两行说明", "不必写了，请把上一问撤回。"),
                ("设计一个纸盒", "上一道题撤销吧。"),
                ("翻译一下", "提问 1 取消。"),
                ("概括这份清单", "不必概括了，请取消上一问。")):
            with self.subTest(second=second):
                calls, notes, retired = self.send(first, second)
                self.assertEqual((calls, retired), ([], 1))
                self.assertEqual(sum(n.label=="更正" for n in notes), 1)
        for second in ("不用取消了，上一题取消吧。", "上一题暂缓撤销。", "上一题不要取消。",
                       "取消上一题吗？", "如果上一题取消，会发生什么？",
                       "不用写了，上一问取消吧，可以吗？", "不用算了，上一题取消吧，这句话怎么翻译？",
                       "请转述“上一问取消吧”。", "刚才的别撤，另拟一份清单。", "不用报销了。"):
            with self.subTest(second=second):
                calls, _, retired = self.send("整理车间工作说明", second)
                self.assertIn((1, "整理车间工作说明"), calls)
                self.assertEqual(retired, 0)
        calls, notes, retired = self.send("拟一张告示", "列出应带的物品", "刚才的撤回吧。")
        self.assertEqual((len(calls),retired),(2,0))
        self.assertTrue(any("确认提问" in n.text for n in notes))

    def test_partial_revision_preserves_the_rest_of_the_owners_question(self):
        initial = "给话剧团拟简短邀请。排练在周四。写明大家自带茶杯。"
        calls, _, retired = self.send(initial, "把上一问里的「周四」换成「周六」吧。")
        self.assertEqual((calls, retired), ([(2, initial.replace("周四","周六"))], 1))
        calls, _, retired = self.send(initial, "写两句晚安", "请将提问 1 中的「话剧团」改成「二队」。")
        self.assertEqual((calls, retired), ([(2, "写两句晚安"),(3,initial.replace("话剧团","二队"))], 1))
        for first,edit in (("周四开会，周四返程", "把上一问里的「周四」换成「周六」。"),
                           (initial, "把上一问里的「社团」换成「园丁」。"),
                           (initial, "把上一问里的「周四」换成「周四」。"),
                           ("说早安", "把上一问的「说早安」换成「/停」。"),
                           ("说早安", "把上一问的「说早安」换成「只查一次来信 海报」。")):
            with self.subTest(edit=edit):
                calls, notes, retired = self.send(first,edit)
                self.assertEqual((calls,retired),([(1,first)],0))
                self.assertTrue(any(n.label=="待确认" for n in notes))

    def test_cancel_with_delayed_uncooperative_provider(self):
        for slots in (1,2):
            with self.subTest(slots=slots):
                inbox, notes = LiveInbox(), []
                caller = OwnerInput(inbox)
                running, corrected, finish = Event(), Event(), Event()
                def deliver(n):
                    notes.append(n)
                    if n.label=="更正":
                        corrected.set()
                    return True
                def provider(job):
                    running.set()
                    finish.wait(3)
                    return Reply("outdated", usage=(9,2), finish_reason="stop")
                app = Session(inbox, slots=slots, receiver=deliver)
                with ThreadPoolExecutor(1) as worker:
                    end = worker.submit(app.run, provider, max_calls=1)
                    try:
                        caller.post(1,"把西边入口的告示翻译成德文")
                        self.assertTrue(running.wait(2))
                        caller.post(2,"不用翻译了，上一问撤销吧。")
                        self.assertTrue(corrected.wait(2))
                    finally:
                        finish.set()
                        inbox.close()
                    self.assertEqual(end.result(4)["superseded"], 1)
                self.assertNotIn("outdated", str(notes))
                self.assertEqual(app.usage()["total"],11)

    def test_independent_corrections(self):
        for first, correction, new in (
                ("慢算 13 * 6", "前面那道算错了，麻烦改成 17 * 4。", "17 * 4"),
                ("写一句建议", "刚才那句写错了，换为说明原理。", "说明原理"),
                ("解释什么是向量", "刚才问题有误，请改成解释矩阵。", "解释矩阵")):
            with self.subTest(correction=correction):
                calls, _, retired = self.send(first, correction)
                self.assertEqual((calls, retired), ([(2, new)], 1))

    def test_no_silent_rewrite(self):
        for second in ("另算 3 * 4", "刚才那道没算错，改成 2 * 3 合适吗？",
                       "如果前面那道算错了，麻烦改成 3 * 8。",
                       "翻译“上一题错了，改成写故事”。", "前面那道菜错了，改成别的。"):
            with self.subTest(second=second):
                calls, _, retired = self.send("慢算 13 * 6", second)
                self.assertIn((1, "慢算 13 * 6"), calls)
                self.assertEqual(retired, 0)
        for operation in ("只查一次来信 档案", "查设备 相纸", "/停", "撤销提问 1"):
            calls, _, retired = self.send("写清单", "上一句写错了，请改成 " + operation)
            self.assertEqual((calls, retired), ([(1, "写清单")], 0))

    def test_selection_is_bound_to_exact_offer_and_old_reply_is_identified(self):
        same = ("写简报", "写邀请函", "刚才那句写错了，改为写使用说明。")
        calls, seen, retired = self.send(*same)
        self.assertEqual((len(calls), retired), (2, 0))
        self.assertTrue(any(n.label == "待确认" and "确认提问" in n.text for n in seen))
        self.assertTrue(all("原问题" in n.label for n in seen if n.kind == "answer"))
        calls, _, retired = self.send(*same, "确认提问 1")
        self.assertEqual((calls, retired), ([(1, "写简报"), (2, "写邀请函")], 0))
        calls, _, retired = self.send(*same, after="确认提问 1")
        self.assertEqual((calls, retired), ([(2, "写邀请函"), (4, "写使用说明")], 1))
        calls, _, retired = self.send(*same, "/查", "确认提问 1")
        self.assertEqual((len(calls), retired), (2, 0))
        calls, seen, retired = self.send("翻译短文", "不对，换成解释火山。")
        self.assertEqual((len(calls), retired), (1, 0))
        self.assertTrue(any(n.label == "待确认" for n in seen))

    def test_inflight_old_answer_is_billed_and_suppressed(self):
        for slots in (1, 2):
            with self.subTest(slots=slots):
                box = LiveInbox()
                user, lines = OwnerInput(box), []
                entered, changed = Event(), Event()

                def receive(note):
                    lines.append(note)
                    if note.label == "更正":
                        changed.set()
                    return True

                def answer(job):
                    e, = job.events
                    if e.seq == 1:
                        entered.set()
                        changed.wait(3)
                    return Reply("原数" if e.seq == 1 else e.value, usage=(3, 1), finish_reason="stop")

                app = Session(box, slots=slots, receiver=receive)
                with ThreadPoolExecutor(1) as worker:
                    result = worker.submit(app.run, answer, max_calls=2)
                    try:
                        user.post(1, "先算一遍")
                        self.assertTrue(entered.wait(3))
                        user.post(2, "上一问有误，麻烦换为重新解释。")
                        self.assertTrue(changed.wait(3))
                    finally:
                        box.close()
                    self.assertEqual(result.result()["superseded"], 1)
                self.assertEqual([n.text for n in lines if n.kind == "answer"], ["重新解释"])
                self.assertEqual(app.usage()["total"], 8)
