"""Verify actual owner receipts on the live queue with an in-memory source."""
from concurrent.futures import ThreadPoolExecutor
from threading import Condition, Event
import unittest

from eventlab.hub import EventHub, Feed
from eventlab.model import Reply
from eventlab.topics import FocusSession, FocusOwner
from eventlab.topic_intent import TopicIntent, TopicNames, _contains


class Desk:
    def __init__(self, route="notify", *, model=None, once=True):
        self.route = route
        self.maps = {"print": {}, "radio": {}}
        self.permits = {}
        self.notes = []
        self.seq = 0
        self.lock = Condition()

        def feed(name):
            current = self.maps[name]

            def permit(person, key, version, purpose):
                return (person == "me" and current[key]["v"] == version
                        and purpose in self.permits[name, key])

            return Feed(current.get, permit, columns={"version": "v", "text": "body"})

        self.hub = EventHub("me", {k: feed(k) for k in self.maps})
        self.app = FocusSession(self.hub, receiver=self.receive, allow_once=once, window=20,
                                source_labels={"print": "构建流", "radio": "广播流"},
                                on_chat_limit="report", work="suggest" if model else "local")
        self.owner = FocusOwner(self.hub)
        self.pool = ThreadPoolExecutor(1)
        self.done = self.pool.submit(self.app.run, model, max_calls=8 if model else 0)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.hub.close()
        try:
            self.done.result(timeout=6)
        finally:
            self.pool.shutdown()

    def receive(self, note):
        with self.lock:
            self.notes.append(note)
            self.lock.notify_all()
        return True

    def wait(self, start, text):
        if not text:
            return

        def find():
            return next((n for n in self.notes[start:] if text in n.text), None)

        with self.lock:
            if not self.lock.wait_for(find, timeout=3):
                raise AssertionError((text, self.notes[start:], self.done.done()))
            return find()

    def say(self, text, expect=None):
        self.seq += 1
        start = len(self.notes)
        action = self.owner.work
        if text.startswith("只查一次来信 "):
            action = self.owner.post_once
        elif text.startswith("/"):
            action = self.owner.post
        action(self.seq, text)
        return self.wait(start, expect)

    def put(self, key, version, text, expect=None, *, source="print",
            rights=("read", "push", "invalidate")):
        start = len(self.notes)
        self.maps[source][key] = {"v": version, "body": text}
        self.permits[source, key] = rights
        port = self.hub.port(source)
        if self.route == "notify":
            port.notify(key)
        else:
            port.refresh([key])
        return self.wait(start, expect)


class TopicTests(unittest.TestCase):
    def test_owner_scope_change_and_single_use(self):
        for route in ("notify", "refresh"):
            with self.subTest(route=route), Desk(route) as d:
                d.put("id", 1, "彩页签印不归这个来源。", source="radio")
                choice = d.say("构建流那边要是提到「彩页签印」就跟我说一声", "可输入")
                self.assertEqual(choice.choices, ("采用关注 1",))
                self.assertEqual(choice.origin, ("manual", 1))
                d.say("关注设置", "没有关注")
                d.say(choice.choices[0], "建议无效")
                self.assertEqual(d.app.topics, ())
                d.say("关注 print「彩页签印」", "已关注")
                r = d.put("id", 1, "彩页签印在校对间。", "校对间")
                self.assertEqual((r.kind, r.reference), ("push", "F1"))
                d.say("查看待办", "没有已核实")
                d.say("/停", "暂停所有提醒")
                d.say("F1", "未读取正文")
                d.say("只查一次来信 F1", "校对间")
                d.say("F1", "未读取正文")
                d.say("/开", "恢复全部提醒")
                d.put("id", 2, "暂停交付。", "F1 已变化")
                d.say("只查一次来信 F1", "未读取正文")
                r = d.put("id", 3, "彩页签印移到左边。", "左边")
                self.assertEqual(r.reference, "F2")
                d.say("F1", "未读取正文")
                d.say("F2", "左边")
                d.put("id", 3, "彩页签印移到左边。", rights=("invalidate",))
                d.say("只查一次来信 F2", "未读取正文")
                d.say("清空关注", "已清空")
                d.say("撤销关注操作", "已撤销")
                d.say("取消关注 构建流「彩页签印」", "已取消")
                d.put("new", 1, "彩页签印再送一份。")
                d.say("关注设置", "没有关注")
            self.assertEqual(d.app.usage()["calls"], 0)
            self.assertFalse(any("不归这个来源" in n.text or "再送一份" in n.text for n in d.notes))

    def test_distinct_identity_and_permission(self):
        for route in ("notify", "refresh"):
            with self.subTest(route=route), Desk(route) as d:
                d.say("关注 print「ID-7」", "已关注")
                d.put("x", 1, "ID-70 无关")
                first = d.put("a", 1, "ID-7 再印", "再印")
                d.say("只查一次来信 ID-7", "再印")
                second = d.put("b", 1, "ID-7 再印", "再印")
                d.say("只查一次来信 ID-7", "不止一封")
                d.say("只查一次来信 " + first.reference, "再印")
            self.assertNotEqual(first.reference, second.reference)
            self.assertFalse(any("无关" in n.text for n in d.notes))
            self.assertEqual(d.app.resolve_topic(first.reference), ("print", "a", 1))
            d.permits["print", "a"] = ()
            self.assertIsNone(d.app.resolve_topic(first.reference))
            self.assertEqual(d.app.resolve_topic(second.reference), ("print", "b", 1))
            d.maps["print"]["b"] = {"v": 1, "body": "ID-7 同版有争议"}
            self.assertIsNone(d.app.resolve_topic(second.reference))

    def test_read_only_and_no_once(self):
        with Desk(once=False) as d:
            d.say("关注 print「海报」", "已关注")
            d.put("a", 1, "海报重制", rights=("read",))
            item = d.say("查看关注", "重制")
            self.assertEqual(item.kind, "answer")
            d.say("只查一次来信 " + item.reference, "未读取正文")
            d.say("只查一次来信 海报", "未读取正文")
        self.assertFalse(any(n.kind == "push" for n in d.notes))

    def test_provider_has_no_authority(self):
        sent = []
        replies = iter(['{"intent":"silence_everything","term":""}',
                        '{"intent":"follow_topic","term":"换台"}',
                        '{"intent":"follow_topic","term":"晨报"}'])

        def model(job):
            self.assertIsInstance(job, TopicIntent)
            sent.append(job.messages())
            self.assertNotIn("silence_everything", job.response_schema()["properties"]["intent"]["enum"])
            return Reply(next(replies), usage=(18, 4), finish_reason="stop")

        with Desk(model=model) as d:
            d.put("a", 1, "晨报尚未核价")
            d.say("关注 未知「例词」", "请明确来源")
            d.say("构建流和广播流的晨报都给我", "请明确来源")
            d.say("我没说要停掉构建流", "请明确来源")
            d.say("构建流再来晨报请告诉我", "请明确来源")
            offer = d.say("请帮我盯住构建流的晨报", "请核对建议")
            self.assertEqual(offer.choices, ("采用关注 5",))
            self.assertEqual(offer.origin, ("manual", 5))
            d.say("确认 5", "未读取事项")
            d.say("关注设置", "没有关注")
        self.assertEqual(d.app.work.mode, "all")
        self.assertEqual(len(sent), 3)
        self.assertTrue(all(len(m) == 2 and "<来源>" in m[1]["content"] for m in sent))
        self.assertNotIn("核价", str(sent) + str(d.notes))

    def test_delay_superseded(self):
        started, release = Event(), Event()

        def model(job):
            started.set()
            release.wait(3)
            return Reply('{"intent":"follow_topic","term":"晨报"}', usage=(8, 4), finish_reason="stop")

        with Desk(model=model) as d:
            d.say("我还想看构建流的晨报")
            self.assertTrue(started.wait(2))
            d.say("关注设置", "没有关注")
            release.set()
        self.assertFalse(any("请核对建议" in n.text for n in d.notes))
        self.assertEqual(d.app.usage()["total"], 12)

    def test_approval_is_immediate_explicit_single_use_and_scoped(self):
        with Desk() as d:
            d.say("构建流请替我看看「港口」", "采用关注 1")
            d.say("采用关注 1", "已关注")
            d.say("采用关注 1", "建议无效")
            d.say("广播流里有「夏至」就告诉我", "采用关注 4")
            d.say("关注设置", "港口")
            d.say("采用关注 4", "建议无效")
            d.put("k", 1, "港口转运暂停。", "转运暂停")
            d.put("x", 1, "夏至展已定。", source="radio")
            review = d.say("撤销关注操作", "未撤销")
            self.assertEqual(review.active, (("print", "港口"),))
            d.say(f"撤销关注操作 版本{review.revision}", "已撤销")
            d.say("关注设置", "没有关注")
        self.assertFalse(any("展已定" in n.text for n in d.notes))
        self.assertEqual(sum(n.kind == "push" for n in d.notes), 1)

    def test_name_and_term_boundaries(self):
        with self.assertRaises(ValueError):
            TopicNames(("abc", "def"), {"abc": "印务", "def": "印务"})
        names = TopicNames(("abc", "def"), {"abc": "印务", "def": "词典"})
        self.assertEqual(names.grounded("印务的「词典」"), ("abc", "词典"))
        self.assertIsNone(names.grounded("印务的「新词」及「造句」"))
        self.assertFalse(_contains("ID-73", "ID-7"))
        self.assertTrue(_contains("ID-73和ID-7", "ID-7"))


class SettledTopics(unittest.TestCase):
    def terminal(self, outcome, rights, enabled=True, allow_gate=True, late_change=None):
        from contextlib import contextmanager
        current = dict(version=1, text="更换标签", state="open")
        allowed = set(("read", "push", "invalidate"))
        seen = []
        checks = []
        first = Event()
        hub = EventHub("owner", {"tasks":Feed(lambda key: dict(current),
                                               lambda who,k,v,p: v == current["version"] and p in allowed)})
        owner = FocusOwner(hub)

        @contextmanager
        def gate(access):
            checks.append(access)
            if late_change and access.version == 2 and "status" in access.purposes:
                if late_change == "reopen":
                    current.update(version=3, state="open")
                else:
                    allowed.discard(late_change)
            yield (allow_gate and current["version"] == access.version
                   and access.purposes <= allowed) or access.version == 1

        def collect(note):
            seen.append(note)
            if note.kind=="push":
                first.set()
            return True

        app = FocusSession(hub, topic_gate=gate, topic_outcomes=("tasks",) if enabled else (),
                           receiver=collect, window=5)
        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(app.run, None, max_calls=0)
            try:
                owner.follow(1,"tasks","标签")
                port = hub.port("tasks")
                port.notify("report")
                self.assertTrue(first.wait(2))
                allowed.clear()
                allowed.update(rights)
                current.update(state=outcome,version=2,text="新的内容不能出现在更正中")
                port.refresh(["report"])
                port.notify("report")
                owner.work(2,"F1")
            finally:
                hub.close()
            result.result(3)
        self.assertNotIn("新的内容",str(seen))
        self.assertTrue(any("未读取正文" in r.text for r in seen))
        return [r for r in seen if r.kind=="push"],checks

    def test_status_decline_can_only_fall_back_to_a_separately_authorized_same_version(self):
        grants = {"read", "push", "status", "invalidate"}
        for lost in ("read", "push", "status", "invalidate", "reopen"):
            with self.subTest(lost=lost):
                notes, checks = self.terminal("cancelled", grants, late_change=lost)
                self.assertEqual(checks[1].purposes, grants)
                if lost in ("invalidate", "reopen"):
                    self.assertEqual(len(checks), 2)
                    self.assertEqual(len(notes), 1)
                else:
                    self.assertEqual(len(checks), 3)
                    self.assertEqual(checks[-1].purposes, {"invalidate"})
                    self.assertEqual(checks[-1].version, 2)
                    self.assertEqual([n.status for n in notes], ["current", "unavailable"])
                    self.assertNotIn("已取消", notes[-1].text)

    def test_final_state_needs_explicit_source_and_all_live_purposes(self):
        all_grants = {"read","push","status","invalidate"}
        for state,text in (("done","已完成"),("cancelled","已取消")):
            notes,checks = self.terminal(state,all_grants)
            self.assertEqual([r.status for r in notes],["current",state])
            self.assertEqual(checks[-1].purposes,all_grants)
            self.assertIn(text,notes[1].text)
            self.assertEqual(notes[1].reference,"F1")
            for missing in all_grants:
                notes,checks = self.terminal(state,all_grants-{missing})
                if missing=="invalidate":
                    self.assertEqual(len(notes),1)
                else:
                    self.assertEqual(notes[-1].status,"unavailable")
                    self.assertEqual(checks[-1].purposes,{"invalidate"})
                    self.assertNotIn(text,notes[-1].text)
            notes,_ = self.terminal(state,all_grants,enabled=False)
            self.assertEqual(notes[-1].status,"unavailable")
            notes,_ = self.terminal(state,all_grants,allow_gate=False)
            self.assertEqual(len(notes),1)


class ScopeChangeTests(unittest.TestCase):
    def test_multiple_choices_have_distinct_effects_on_receipts(self):
        for route in ("notify", "refresh"):
            with self.subTest(route=route), Desk(route) as d:
                d.say("关注 print「检验单」", "已关注")
                d.say("关注 radio「检验单」", "已关注")
                old = d.say("关注 print「物资」", "已关注")
                d.put("k", 1, "检验单 A19，原定北门", "F1")
                options = d.say("构建流的检验单以后只要「A19」", "替换关注")
                self.assertEqual(d.app.topics, old.active)
                self.assertEqual(options.choices, ("追加关注 4", "替换关注 4 1", "替换关注 4 2"))
                self.assertEqual([o.old for o in options.options], ["", "检验单", "物资"])
                self.assertEqual(options.revision, old.revision)
                self.assertIn("原有 2 项继续提醒", options.text)
                d.put("t", 1, "检验单 A20 仍在原范围", "仍在原范围")
                change = d.say(options.choices[1], "已替换")
                self.assertEqual(change.revision, old.revision+1)
                self.assertEqual(change.active, (("print","A19"),)+old.active[1:])
                d.say("只查一次来信 F1", "未读取正文")
                d.put("i", 1, "检验单 A190，不应误读")
                d.put("j", 1, "检验单 A20，不应误读")
                d.put("k", 2, "检验单 A19，改到东门", "改到东门")
                d.put("k", 1, "检验单，另一处保留", "另一处保留", source="radio")
                d.put("q", 1, "物资继续送达", "物资继续送达")
                back = d.say("撤销关注操作", "已撤销")
                self.assertEqual(back.active, old.active)
                self.assertEqual(back.revision, old.revision+2)
                d.say("只查一次来信 F1", "未读取正文")
                d.put("t", 2, "检验单 A20 再次更新", "再次更新")
                self.assertEqual(sum(n.kind=="push" for n in d.notes), 6)
                self.assertNotIn("不应误读", str(d.notes))

    def test_add_or_replace_is_not_implicit(self):
        with Desk() as d:
            before = d.say("关注 print「松树」", "已关注")
            d.say("构建流给我留意「落叶松」", "追加关注")
            d.say("采用关注 2", "建议无效")
            self.assertEqual(d.app.topics, before.active)
            offer = d.say("构建流把「松树」改成「落叶松」", "追加关注")
            change = d.say(offer.choices[0], "已关注")
            self.assertEqual(change.active, before.active+(("print","落叶松"),))
            d.say(offer.choices[1], "建议无效")
            self.assertEqual(d.app.topics, change.active)
            d.say("构建流的「白桦」与「红豆杉」", "请明确来源")
            d.say("构建流和广播流的「白桦」", "请明确来源")
            self.assertEqual(d.app.topics, change.active)

    def test_simple_topic_buttons_require_a_current_same_port_offer(self):
        with Desk() as d:
            pick = d.say("构建流请关注「交班本」", "可输入")
            other = FocusOwner(d.hub, key="secondary")
            start = len(d.notes)
            other.work(2, pick.choices[0])
            d.wait(start, "建议无效")
            self.assertFalse(d.app.topics)
            pick = d.say("构建流请关注「交班本」", "可输入")
            created = d.say(pick.choices[0], "已关注")
            self.assertEqual(created.origin, ("manual", 3))
            d.say(pick.choices[0], "建议无效")
            remove = d.say("构建流别再看「交班本」", "可输入")
            self.assertEqual(remove.choices, ("采用关注 5",))
            self.assertIn("不再关注", remove.text)
            d.say("/停", "暂停所有提醒")
            d.say("/开", "恢复")
            d.say(remove.choices[0], "建议无效")
            self.assertEqual(d.app.topics, (("print", "交班本"),))
            remove = d.say("构建流别再看「交班本」", "可输入")
            d.say(remove.choices[0], "已取消这项关注")
            self.assertFalse(d.app.topics)

    def test_simple_offer_expiry_revision_and_identity(self):
        from eventlab.domain import Event as Turn
        from eventlab.topic_change import propose
        e = Turn(10, "chat", "desk", 4, "读本部的「图册」")
        p = propose(e, 20, 1, 2, (), "follow", ("head", "图册"), "本部")
        cmd = p.message(1, True).choices[0]
        turn = Turn(21, "chat", "desk", 5, cmd)
        self.assertEqual(cmd, "采用关注 4")
        self.assertEqual(p.selected(turn, 60019, 1, 2, ()), p.options[0])
        self.assertIsNone(p.selected(turn, 60020, 1, 2, ()))
        self.assertIsNone(p.selected(turn, 22, 1, 4, ()))
        self.assertIsNone(p.selected(turn, 22, 2, 2, ()))
        other = Turn(21, "chat", "other", 5, cmd)
        self.assertIsNone(p.selected(other, 22, 1, 2, ()))

    def test_choice_cannot_move_across_owner_ports_or_survive_control(self):
        with Desk() as d:
            old = d.say("关注 print「陈列」", "已关注")
            pick = d.say("构建流请只看「陈列架」", "替换关注")
            start = len(d.notes)
            FocusOwner(d.hub, key="other").work(1, pick.choices[-1])
            d.wait(start, "建议无效")
            d.say(pick.choices[-1], "建议无效")
            pick = d.say("构建流请只看「陈列架」", "替换关注")
            d.say("/停")
            d.say(pick.choices[-1], "建议无效")
            self.assertEqual(d.app.topic_revision, old.revision)
            self.assertEqual(d.app.topics, old.active)

    def test_sdk_version_capacity_no_merge_or_undo_loss(self):
        with Desk() as d:
            def attempt(term, revision, expected):
                start = len(d.notes)
                d.seq += 1
                d.owner.replace(d.seq, "print", "物料00", term, expected_revision=revision)
                return d.wait(start, expected)

            for i in range(16):
                full = d.say(f"关注 print「物料{i:02d}」", "已关注")
            with self.assertRaises(ValueError):
                attempt("物料17", True, None)
            with self.assertRaises(ValueError):
                attempt(" ", full.revision, None)
            rejected = attempt("物料01", full.revision, "未替换")
            self.assertEqual(rejected.active, full.active)
            options = d.say("构建流请只看「物料17」", "替换关注")
            self.assertEqual(len(options.choices), 16)
            self.assertTrue(all(o.action=="replace" for o in options.options))
            done = attempt("物料17", full.revision, "已替换")
            self.assertEqual(done.active[0], ("print","物料17"))
            self.assertEqual(done.active[1:], full.active[1:])
            attempt("物料18", full.revision, "未替换")
            review = d.say("撤销关注操作", "未撤销")
            self.assertEqual((review.active, review.revision), (done.active, done.revision))
            start = len(d.notes)
            d.seq += 1
            d.owner.undo(d.seq, expected_revision=review.revision)
            restored = d.wait(start, "已撤销")
            self.assertEqual(restored.active, full.active)
            stale = attempt("物料18", full.revision, "未替换")
            self.assertEqual(stale.active, full.active)
            self.assertEqual(stale.revision, full.revision+2)
            pending = d.say("撤销关注操作", "关注未变")
            self.assertEqual(stale.revision, pending.revision)

    def test_model_is_not_needed_for_explicit_spans_and_cannot_choose_operation(self):
        def model(job):
            if "装订" not in job.masked:
                raise AssertionError("literal choice was sent to a model")
            return Reply('{"intent":"follow_topic","term":"装订"}', usage=(9,4), finish_reason="stop")

        with Desk(model=model) as d:
            old = d.say("关注 print「盖章」", "已关注")
            d.say("构建流改成「清册」", "替换关注")
            q = d.say("只留意构建流的装订吧", "替换关注")
            self.assertEqual(d.app.topics, old.active)
            self.assertEqual(q.choices, ("追加关注 3", "替换关注 3 1"))
            self.assertIn("盖章", q.text)
            self.assertIn("装订", q.text)
            d.say(q.choices[1], "已替换")
        self.assertEqual(d.app.usage()["total"], 13)

    def test_owner_can_choose_a_literal_locally_without_repeating_the_source(self):
        with Desk() as d:
            d.say("关注 print「清单」", "已关注")
            message = d.say("构建流中的树苗清单只看云杉苗", "选词 2")
            self.assertEqual(message.source, "print")
            self.assertEqual(message.terms, ("清单",))
            d.seq += 1
            pos = len(d.notes)
            d.owner.select(d.seq, message.answer_to, "云杉苗")
            notice = d.wait(pos, "替换关注")
            self.assertEqual(d.app.topic_revision, message.revision)
            receipt = d.say(notice.choices[1], "已替换")
            self.assertEqual(receipt.active, (("print","云杉苗"),))
            d.put("a", 1, "清单进度不用再报")
            d.put("b", 1, "云杉苗缺两袋", "缺两袋")
            self.assertEqual([n.reference for n in d.notes if n.kind=="push"], ["F1"])
        self.assertFalse(d.app.out["calls"])

    def test_selection_is_unique_bound_and_cannot_create_instructions(self):
        with Desk() as d:
            for phrase, word in (("构建流只看 A27","A2"), ("构建流的样张","构建流"),
                                 ("构建流试印","合成词"), ("构建流有海报就叫我，海报很重要","海报")):
                q = d.say(phrase,"选词")
                d.say(f"选词 {q.answer_to}「{word}」", "选词未生效")
            q = d.say("构建流给我看勘误","选词")
            d.say("关注设置","没有关注")
            d.say(f"选词 {q.answer_to}「勘误」","选词未生效")
            self.assertEqual(d.app.topics, ())
            self.assertEqual(d.app.topic_revision, 0)

    def test_clarify_after_bad_extraction_and_never_apply_it(self):
        def provider(job):
            return Reply('{"intent":"follow_topic","term":"<来源>的水泥"}', usage=(9,4), finish_reason="stop")

        with Desk(model=provider) as d:
            result = d.say("下次构建流的水泥有消息请叫我","选词 1")
            self.assertEqual(result.terms, ())
            d.say("选词 1「水泥」","采用关注 2")
            self.assertEqual(d.app.topics, ())
            d.say("采用关注 2","已关注")
        self.assertEqual(d.app.usage()["total"], 13)

    def test_busy_local_selection_supersedes_only_pending_proposal(self):
        started, finish = Event(), Event()
        def provider(job):
            started.set()
            finish.wait(3)
            return Reply("independent answer", usage=(11,2), finish_reason="stop")
        with Desk(model=provider) as d:
            d.seq += 1
            d.owner.post(d.seq,"写个小故事")
            try:
                self.assertTrue(started.wait(2))
                d.say("构建流报到港时间就喊我","选词 2")
                d.say("选词 2「到港时间」","采用关注 3")
                settings = d.say("采用关注 3","已关注")
                self.assertEqual(settings.active,(("print","到港时间"),))
            finally:
                finish.set()
        self.assertTrue(any("independent answer" in n.text for n in d.notes))
        self.assertEqual(d.app.usage()["total"],13)

    def test_proposal_age_checked_at_acceptance(self):
        from eventlab.domain import Event as Turn
        from eventlab.topic_change import propose
        old = (("print","树苗"),)
        e = Turn(10, "chat", "mine", 1, "看印刷的「营养液」")
        plan = propose(e, 20, 1, 7, old, "follow", ("print","营养液"), "印刷")
        reply = Turn(30, "chat", "mine", 2, "替换关注 1 1")
        self.assertEqual(plan.selected(reply, 60019, 1, 7, old), plan.options[1])
        self.assertIsNone(plan.selected(reply, 60020, 1, 7, old))
        self.assertIsNone(plan.selected(reply, 30, 1, 9, old))
        self.assertIsNone(plan.selected(reply, 30, 2, 7, old))
        self.assertIsNone(plan.selected(reply, 30, 1, 7, ()))

    def test_undo_review_true_target_and_stale_replay(self):
        with Desk() as d:
            base = d.say("关注 print「釉料」", "已关注")
            old = d.say("关注 radio「温室」", "已关注")
            d.say("关注 print「釉料」", "关注未变")
            hold = d.say("撤销关注操作", "未撤销")
            self.assertIn("广播流「温室」", hold.text)
            self.assertEqual(hold.active, old.active)
            d.put("x", 1, "温室有新信", "温室有新信", source="radio")
            latest = d.say("关注 print「陶土」", "已关注")
            stale = d.say(f"撤销关注操作 版本{hold.revision}", "版本不符")
            self.assertEqual(stale.active, latest.active)
            restored = d.say(f"撤销关注操作 版本{latest.revision}", "已撤销")
            self.assertEqual(restored.active, old.active)
            self.assertNotEqual(restored.active, base.active)
            self.assertEqual(d.say("撤销关注操作", "关注未变").active, old.active)

    def test_muted_preview_hides_previous_term_but_allows_explicit_undo(self):
        with Desk() as d:
            prior = d.say("关注 print「旧题签」", "已关注")
            changed = d.say("清空关注", "已清空")
            d.say("清空关注", "关注未变")
            d.say("/停", "暂停")
            review = d.say("撤销关注操作", "未撤销")
            self.assertNotIn("旧题签", str(review))
            restored = d.say(f"撤销关注操作 版本{changed.revision}", "已撤销")
            self.assertEqual(restored.active, prior.active)
