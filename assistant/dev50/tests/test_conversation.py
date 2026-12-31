"""Real owner and receiver, deterministic replies. No prompts or tasks from an external inbox."""
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.session import OwnerInput, Session, QuestionNotice


def decision(action, text="新稿"):
    return json.dumps({"action": action, "text": text}, ensure_ascii=False)


def example(lines, decisions, *, limit=10, slots=1, on_note=None):
    box, notes, prompts = LiveInbox(), [], {}
    owner = OwnerInput(box)
    def reply(job):
        n = job.events[0].seq
        prompts[n] = job.messages()
        response = decisions[n]
        if isinstance(response, Exception):
            raise response
        if isinstance(response, Reply):
            return response
        return Reply(response, usage=(4, 2), finish_reason="stop")

    def receive(note):
        notes.append(note)
        if on_note and on_note(note, owner):
            box.close()
        return True

    app = Session(box, slots=slots, conversation=True, on_chat_limit="report", receiver=receive)
    for n, line in enumerate(lines, 1):
        owner.post(n, line)
    if on_note is None:
        box.close()
    with ThreadPoolExecutor(1) as worker:
        run = worker.submit(app.run, reply, max_calls=limit)
        try:
            summary = run.result(3)
        finally:
            if box.live():
                box.close()
    return notes, prompts, summary, app.usage()


def visible(notes):
    return [(n.answer_to, n.text) for n in notes if n.kind == "answer"]


class ConversationTests(unittest.TestCase):
    def test_explicit_opt_in_and_single_port(self):
        with self.assertRaises(ValueError):
            Session(LiveInbox(), conversation=True, capture=True)
        for value in (None, 0, True, 70000):
            with self.assertRaises(ValueError):
                Session(LiveInbox(), conversation=True, answer_wait_ms=value)
        box, seen, calls = LiveInbox(), [], []
        a, b = OwnerInput(box, "alpha"), OwnerInput(box, "beta")
        a.post(1, "私人草稿 A")
        b.post(1, "独立材料 B")
        a.post(2, "清空对话")
        b.post(2, "把 B 改成两段")
        a.post(3, "重新开始")
        box.close()
        def provider(job):
            calls.append((job.events[0].key, job.messages()))
            return Reply(decision("EDIT") if getattr(job, "intent_only", False) else "普通答复")
        app = Session(box, conversation=True, receiver=lambda n: seen.append(n) is None)
        r = app.run(provider)
        self.assertNotIn("私人草稿", str(calls))
        self.assertTrue(any(key == "beta" and len(prompt) == 4 for key, prompt in calls))
        self.assertTrue(all(len(prompt) == 2 for key, prompt in calls if key == "alpha"))
        self.assertEqual((r["answers"], r["calls"]), (2, 3))

    def test_new_edit_and_restore(self):
        for slots in (1, 2):
            for mode in ("NEW", "EDIT"):
                notes, _, summary, bill = example(["画册主题是岩壁。", "再写一行。"],
                                                 {1:"草稿", 2:decision(mode)}, slots=slots)
                self.assertEqual(bill["total"], 12)
                self.assertEqual(summary["held"], int(mode=="EDIT"))
                expected = {2:"新稿", 1:"草稿"} if mode=="NEW" else {2:"新稿"}
                self.assertEqual(len(visible(notes)), len(expected))
                self.assertEqual(dict(visible(notes)), expected)
        def restore(note, port):
            if isinstance(note, QuestionNotice) and note.label == "更正":
                self.assertEqual(note.targets, (1,))
                port.post(3, note.choices[0])
                return True
        notes, _, result, _ = example(["先写一句", "更简洁一点"], {1:"长", 2:decision("EDIT")}, on_note=restore)
        self.assertEqual(dict(visible(notes)), {1:"长", 2:"新稿"})
        self.assertEqual(result["held"], 0)

    def test_invalid_output_or_permission_claim_does_not_pick_a_task(self):
        for answer in (decision("ASK"), '{"action":"NEW","action":"EDIT","text":"空"}',
                       '{"action":"NEW","text":"发","privilege":true}', '{"action":"EDIT","text":"\ud800"}',
                       Reply(decision("EDIT"), finish_reason="length")):
            notes, _, r, _ = example(["请写一句", "改短"], {1:"草稿", 2:answer})
            self.assertEqual(visible(notes), [])
            self.assertEqual((r["held"],r["pending_confirmation"]),(1,1))
            prompt, = [n for n in notes if isinstance(n, QuestionNotice)]
            self.assertIn("单独答 2", prompt.choices)
            self.assertIn("/撤 2", prompt.text)
        notes, _, r, _ = example(["写标题", "我想了解提醒"], {1:"小字",2:decision("NEW","已暂停所有提醒。")})
        self.assertIn("没有改设置",dict(visible(notes))[2])

    def test_link_uses_only_the_explicit_selection(self):
        def choose(note, port):
            if isinstance(note, QuestionNotice) and note.label == "待确认":
                self.assertEqual(set(note.targets), {1,2})
                self.assertIn("接着改 3 1", note.choices)
                port.post(4, "接着改 3 1")
                return True
        tasks = ["写一条灰鲸剪影的图注", "拟一份铅笔报价", "那份改短"]
        notes, jobs, r, bill = example(tasks, {1:"长鲸", 2:decision("NEW","报价"),
                                     3:decision("ASK"),4:decision("EDIT","鲸")}, on_note=choose)
        self.assertEqual(dict(visible(notes)),{2:"报价",4:"鲸"})
        self.assertNotIn("铅笔", str(jobs[4]))
        self.assertIn("灰鲸", str(jobs[4]))
        self.assertEqual((r["calls"], bill["total"]),(4,24))

    def test_a_choice_may_overlap_another_pending_edit(self):
        def choose(note, port):
            if isinstance(note, QuestionNotice) and note.answer_to == 2:
                port.post(5, "单独答 2")
                return True
        tasks = ["环境周宣传", "瓷釉色卡编号", "瓷釉色卡编号要短", "打印名牌"]
        notes, _, r, bill = example(tasks, {1:"宣传", 2:decision("ASK"),
                                3:decision("EDIT","C"),4:decision("NEW","名牌"),5:"色卡"}, on_note=choose)
        self.assertEqual((r["calls"], bill["total"]),(5,30))
        self.assertEqual(dict(visible(notes)), {4:"名牌",5:"色卡"})
        self.assertFalse(any("另取提问 2" in n.text for n in notes))

    def test_cancel_earlier_task_retains_independent_turn(self):
        def amend(note, port):
            if note.kind == "answer" and note.answer_to == 2:
                port.cancel(3, 1)
                port.revise(4, 2, "只要编号")
                return True
        notes, _, _, _ = example(["拟标语", "拟编号"], {1:"备选",2:decision("NEW","C"),4:"C1"}, on_note=amend)
        self.assertEqual(dict(visible(notes)), {2:"C",4:"C1"})

    def test_clarification_when_budget_or_transport_fails(self):
        for budget, failure in ((1, None),(2,TimeoutError("local provider"))):
            notes, _, r, bill = example(["旧问题","把它改短"], {1:"旧稿",2:failure}, limit=budget)
            self.assertEqual((r["answers"], r["unanswered"], r["held"]), (0,1,1))
            self.assertEqual(bill["calls"],budget)
            self.assertTrue(any(n.kind=="failure" for n in notes))
            self.assertTrue(any("/撤 2" in n.text for n in notes))

    def test_owner_can_clear_before_a_late_reply(self):
        box, got = LiveInbox(), []
        owner = OwnerInput(box)
        start, cleared = Event(), Event()
        def provider(job):
            start.set()
            self.assertTrue(cleared.wait(3))
            return Reply("旧答", usage=(5, 1))
        def receiver(note):
            got.append(note)
            if note.label == "对话已清空":
                cleared.set()
            return True
        app = Session(box, conversation=True, receiver=receiver)
        with ThreadPoolExecutor(1) as worker:
            done = worker.submit(app.run, provider)
            try:
                owner.post(1, "旧稿")
                self.assertTrue(start.wait(2))
                owner.post(2, "清空对话")
            finally:
                box.close()
            self.assertEqual(done.result(4)["answers"],0)
        self.assertEqual(app.usage()["total"], 6)
        self.assertNotIn("旧答", str(got))

    def test_new_tasks_may_use_prior_facts_but_may_not_relay_them_after_withdrawal(self):
        def advance(note, port):
            if note.kind == "answer":
                if note.answer_to == 1:
                    port.post(2, "门牌另拟一张海报")
                if note.answer_to == 2:
                    port.post(3, "海报再加一张简图")
                if note.answer_to == 3:
                    port.cancel(4, 1)
                    port.post(5, "简图再短点")
                if note.answer_to == 5:
                    port.revise(6, 2, "改用新编号")
                    return True
        notes, prompts, _, _ = example(["门牌印上数字 81327"], {
                1: "门牌 81327", 2: decision("NEW","海报 81327"), 3: decision("NEW","简图 81327"),
                5: decision("NEW","简图"),6:"新编号"}, on_note=advance)
        self.assertIn("81327", str(prompts[3]))
        self.assertNotIn("81327", str(prompts[5]))
        self.assertIn("简图", str(prompts[5]))
        self.assertIn((6,"新编号"),visible(notes))

    def test_slow_update_is_not_a_request_to_publish_the_earlier_draft(self):
        notes, running, timed = [], Event(), Event()
        box = LiveInbox()
        owner = OwnerInput(box)
        def receiver(note):
            notes.append(note)
            if isinstance(note, QuestionNotice) and note.answer_to == 3 and note.label == "仍在处理":
                timed.set()
            return True
        def provider(job):
            n = job.events[0].seq
            if n == 1:
                self.assertTrue(running.wait(3))
                return Reply("甲稿")
            if n == 2:
                running.set()
                return Reply(decision("EDIT","乙稿"))
            self.assertTrue(timed.wait(3))
            return Reply(decision("EDIT","丙稿"))
        for n, line in enumerate(("写一份品鉴邀请", "品鉴会改为南岸画室", "南岸画室改为六点开放"),1):
            owner.post(n, line)
        box.close()
        r = Session(box, conversation=True, slots=2, answer_wait_ms=40, receiver=receiver).run(provider)
        self.assertTrue(timed.is_set())
        self.assertEqual(visible(notes), [(3, "丙稿")])
        self.assertEqual((r["calls"],r["pending_confirmation"]), (3,0))
