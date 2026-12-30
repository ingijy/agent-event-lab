"""One authenticated keyboard for mail, work, topics and conversation."""
from concurrent.futures import ThreadPoolExecutor
from threading import Condition, Event
import unittest

from eventlab.hub import EventHub, Feed
from eventlab.model import Reply
from eventlab.topics import FocusOwner, FocusSession


SINGLE = "只这一次，帮我看一下写着“波纹玻璃”的那封来信的原文。"
BODY = "二楼的波纹玻璃请送至东侧走廊"


class Keyboard(unittest.TestCase):
    def start(self, route="notify", *, model=None, once=True, conversation=False, review=False):
        self.rights = {"read", "push", "invalidate"}
        fact = dict(version=1, text=BODY, copies=["me"], participants=["other"], state="open")
        self.rows = {"r": fact}

        def permit(person, key, version, purpose):
            return (person == "me" and self.rows[key]["version"] == version
                    and purpose in self.rights)

        data = Feed(self.rows.get, permit, columns={k:k for k in fact})
        self.hub = EventHub("me", {"paper":data})
        self.user = FocusOwner(self.hub, "counter")
        self.other = FocusOwner(self.hub, "station")
        self.wake = Condition()
        self.notes = []
        self.app = FocusSession(self.hub, receiver=self.receive, allow_once=once,
                                on_chat_limit="report", window=15, conversation=conversation, review_pending=review,
                                work="suggest" if model else "local", source_labels={"paper":"票据箱"})
        pool = ThreadPoolExecutor(1)
        self.addCleanup(pool.shutdown)
        self.run_app = pool.submit(self.app.run, model, max_calls=6 if model else 0)
        self.addCleanup(self.run_app.result, timeout=5)
        self.addCleanup(self.hub.close)
        port = self.hub.port("paper")
        r, = port.notify("r") if route == "notify" else port.refresh(["r"])
        self.assertEqual(r.status, "active")

    def receive(self, note):
        with self.wake:
            self.notes.append(note)
            self.wake.notify_all()
        return True

    def send(self, n, line, *, port=None, submit="submit", kind=None):
        start = len(self.notes)
        owner = port or self.user
        self.assertIsNotNone(getattr(owner, submit)(n, line))

        def check():
            return next((x for x in self.notes[start:]
                         if x.kind == kind or kind is None and x.kind in ("answer","control","notice")), None)

        with self.wake:
            note = self.wake.wait_for(check, timeout=2)
            self.assertTrue(note, (line, self.notes[start:]))
            return note

    def test_mail_and_work_have_the_same_local_controls(self):
        self.start()
        self.assertIn(BODY, self.send(1, "查来信 波纹玻璃").text)
        self.assertIn(BODY, self.send(2, "刚才那封有更新吗？").text)
        paused = self.send(3, "接下来5分钟暂停邮件提醒")
        self.assertIn("来信提醒已暂停", paused.text)
        self.assertIn("其他提醒设置未变", paused.text)
        self.assertIn("来信提醒已暂停", self.send(4, "/查", submit="post").text)
        self.assertIn("暂停所有提醒", self.send(5, "暂停所有提醒").text)
        read = self.send(6, SINGLE)
        self.assertIn(BODY, read.text)
        self.assertIn("知会副本", read.text)
        self.assertIn("未读取正文", self.send(7, "查来信 波纹玻璃").text)
        self.assertIn("已暂停所有提醒", self.send(8, "/查").text)
        self.assertIn("恢复全部提醒", self.send(9, "恢复所有提醒").text)
        self.assertIn("没有已核实", self.send(10, "查看待办").text)
        self.rights.clear()
        self.assertNotIn(BODY, self.send(11, SINGLE).text)
        self.assertEqual(paused.origin, ("counter", 3))

    def test_disabled_feature_and_question_prefix_never_choose_for_the_owner(self):
        sent = []

        def provider(job):
            sent.append(job)
            return Reply("未接收", usage=(1,1), finish_reason="stop")

        self.start("refresh", once=False, model=provider)
        self.send(1, "/停")
        for line in ("问 /开","问 暂停所有提醒","问 "+SINGLE,"问 /撤 1","问 清空对话",
                     "只查一次来信", "来信 导入消息", "改答 ? 错题"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                self.user.submit(2, line)
        self.assertNotIn(BODY, self.send(2, SINGLE).text)
        self.assertIn("未开启", self.send(3, "清空对话").text)
        self.assertIn("暂", self.send(4, "/查").text)
        self.assertEqual(sent, [])

    def test_one_read_does_not_turn_a_followup_into_a_work_prompt(self):
        sent = []

        def provider(job):
            sent.append(job)
            return Reply('{"intent":"unrelated"}', usage=(3,1), finish_reason="stop")

        self.start("refresh", model=provider)
        self.send(1, "/停")
        self.assertIn(BODY, self.send(2, SINGLE).text)
        reply = self.send(3, "那是给谁的？")
        self.assertEqual(sent, [])
        self.assertIn("未读取正文", reply.text)
        self.assertNotIn(BODY, reply.text)
        self.assertEqual(reply.origin, ("counter", 3))

    def test_settings_and_topic_offer_belong_to_their_own_window(self):
        self.start()
        act = self.send(1, "票据箱有「展位变更」就通知我")
        self.assertEqual(act.choices, ("采用关注 1",))
        self.assertEqual(act.origin, ("counter", 1))
        done = self.send(2, act.choices[0])
        self.assertEqual(done.active, (("paper", "展位变更"),))
        self.assertEqual(done.origin, ("counter", 2))
        ctrl = self.send(1, "请把邮件提醒关掉", port=self.other)
        self.assertEqual(ctrl.origin, ("station", 1))
        self.assertIn("来信提醒已暂停", self.send(3, "/查").text)

    def test_search_suggestion_is_bound_to_owner_words_and_rechecks_at_use(self):
        prompts = []
        def provider(job):
            prompts.append(job.messages())
            self.assertIn("find_original", job.response_schema()["properties"]["intent"]["enum"])
            return Reply('{"intent":"find_original","term":"波纹玻璃"}', usage=(9,2), finish_reason="stop")

        self.start(model=provider)
        suggestion = self.send(1, "可否再念一遍提及波纹玻璃的那张通知")
        self.assertEqual(suggestion.origin, ("counter", 1))
        self.assertEqual(suggestion.choices, ("查来信 波纹玻璃",))
        self.assertNotIn(BODY, suggestion.text + str(prompts))
        self.rights.clear()
        self.assertNotIn(BODY, self.send(2, suggestion.choices[0]).text)
        self.assertEqual(len(prompts), 1)

    def test_suggested_actions_never_supply_a_new_keyword_or_select_an_id(self):
        import json
        words = iter(["想象原件", "R2", "停", "路面 第2页", "桥16", "书房"])
        def provider(job):
            return Reply(json.dumps(dict(intent="find_original", term=next(words))), finish_reason="stop")

        self.start("refresh", model=provider)
        for i, text in enumerate(["我记不起来那封东西写了什么", "原件代号R2帮忙核对",
                                  "上次写到停那件事呢", "我想听路面 第2页上的内容",
                                  "桥167那份能否念给我听", "我记得书房有两封关于书房的信"], 1):
            with self.subTest(text=text):
                hit = self.send(i, text)
                self.assertEqual(hit.label, "请指定来信")
                self.assertEqual(hit.choices, ("回查来信", "查看待办", "查看关注"))
                self.assertNotIn(BODY, hit.text)
        self.assertTrue(self.app.state.mail_allowed)

    def test_explaining_consequences_and_asking_about_scope_do_not_apply(self):
        import json
        actions = iter(["explain_policy", "clarify_policy", "read_policy"])
        def provider(job):
            return Reply(json.dumps(dict(intent=next(actions),term="")), finish_reason="stop")

        self.start(model=provider)
        detail = self.send(1, "若暂时不推送，待办还可以看么")
        self.assertIn("仍可主动", detail.text)
        scope = self.send(2, "能否让我专心半天")
        self.assertIn("持续到什么时候", scope.text)
        current = self.send(3, "现在在什么提醒模式下呀")
        self.assertEqual(current.choices, ("事项设置",))
        self.assertEqual(self.app.work.mode, "all")
        self.assertTrue(self.app.state.mail_allowed)
        self.assertEqual(self.send(4, current.choices[0]).origin, ("counter", 4))

    def test_running_question_menu_never_holds_or_selects_another_port(self):
        started, release = Event(), Event()
        calls = []
        def provider(job):
            calls.append(job)
            started.set()
            release.wait(4)
            return Reply("原来的答复", usage=(5,2), finish_reason="stop")

        self.start(model=provider)
        try:
            self.user.submit(1, "问 写一句开场白")
            self.assertTrue(started.wait(2))
            foreign = self.send(1, "有些想法还没说全", port=self.other)
            self.assertNotIn("暂存提问", foreign.text)
            choices = self.send(2, "我还要想想原来的要求")
            self.assertEqual(choices.choices, ("暂存提问 1",))
            self.assertFalse(self.app._ordinary.paused("counter", 1))
            held = self.send(3, choices.choices[0])
            self.assertEqual(held.choices, ("保留提问 1", "/撤 1"))
            self.send(4, held.choices[1])
        finally:
            release.set()
        self.hub.close()
        self.run_app.result(5)
        self.assertFalse(any("原来的答复" in m.text for m in self.notes))
        self.assertEqual(len(calls), 1)

    def test_requested_review_does_not_apply_an_uninterpreted_followup(self):
        started, release = Event(), Event()
        calls = []
        def provider(job):
            calls.append(job)
            started.set()
            release.wait(4)
            return Reply("核对后放行的文字", usage=(2, 2), finish_reason="stop")
        self.start(model=provider, review=True)
        try:
            self.user.submit(1, "问 起草一份检修说明")
            self.assertTrue(started.wait(2))
            offered = self.send(2, "等一下，说明我来弄还是你来弄呢")
            self.assertEqual(offered.origin, ("counter", 2))
            self.assertEqual(offered.targets, (1,))
            self.assertEqual(offered.choices, ("保留提问 1", "/撤 1"))
            self.assertIn("未更改", self.send(1, "保留提问 1", port=self.other).label)
            self.assertEqual(self.send(3, "查看暂存提问").targets, (1,))
            self.assertEqual(len(calls), 1)
        finally:
            release.set()
        self.send(4, "保留提问 1")
        self.hub.close()
        self.run_app.result(5)
        self.assertEqual([x.answer_to for x in self.notes if x.kind=="answer"], [1])
        self.assertEqual(len(calls), 1)

    def test_review_respects_explicit_turns_and_user_ports(self):
        started, release = Event(), Event()
        def provider(job):
            started.set()
            release.wait(4)
            return Reply("正常结果",usage=(1,1),finish_reason="stop")
        self.start(model=provider,review=True)
        try:
            self.user.submit(1, "问 起草一份说明")
            self.assertTrue(started.wait(2))
            self.assertNotEqual(self.send(1, "我来安排吧",port=self.other).label, "插话待核对")
            self.assertEqual(self.send(2, "事项设置").label, "事项设置")
            self.user.submit(3, "问 另外起草一份申请")
            self.assertEqual(self.send(4, "查看暂存提问").targets, ())
        finally:
            release.set()
        self.hub.close()
        self.run_app.result(4)
        self.assertEqual([x.answer_to for x in self.notes if x.kind=="answer"], [1,3])

    def test_quoted_local_command_is_not_a_request_to_change_settings(self):
        self.start(model=lambda job:self.fail("不需要发送引号内的指令"))
        self.assertIn("没有执行",self.send(1, "帮我说明一下「恢复全部事项提醒」这条命令").text)
        self.assertEqual(self.app.usage()["calls"],0)

    def test_can_interrupt_an_actual_inflight_job_without_a_second_call(self):
        sent, started, release = [], Event(), Event()

        def provider(job):
            sent.append(job)
            started.set()
            release.wait(4)
            return Reply("不应出现的答案", usage=(5,2), finish_reason="stop")

        self.start(model=provider, conversation=True)
        try:
            self.user.submit(1, "问 算一下 21 乘以 17")
            self.assertTrue(started.wait(2))
            offer = self.send(2, "先不用算啦，撤回吧。")
            self.assertIn("确认提问", offer.text)
            self.assertEqual(offer.origin, ("counter", 2))
            elsewhere = self.send(1, "查看暂存提问", port=self.other)
            self.assertEqual(elsewhere.targets, ())
            self.assertEqual(self.send(3, "查看暂存提问").targets, (1,))
            self.assertIn("作废", self.send(4, "/撤 1").text)
            self.assertFalse(release.is_set())
        finally:
            release.set()
        self.hub.close()
        self.run_app.result(timeout=3)
        self.assertEqual(len(sent), 1)
        self.assertFalse(any("不应出现" in x.text for x in self.notes))


if __name__ == "__main__":
    unittest.main()
