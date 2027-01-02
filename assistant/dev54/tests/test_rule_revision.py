"""Public, deterministic receiver regressions. All names and readings are synthetic."""
import unittest

from eventlab import replay
from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.mailboxes import Mailboxes
from eventlab.session import Session
from eventlab.topic_intent import TopicNames
from eventlab.topic_scope import review


class Timeline(Mailboxes):
    def __init__(self):
        super().__init__({"desk": lambda *args: True}, explicit_recipients=True)
        self.now = 0
        self.actions = []

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.actions and (deadline is None or self.actions[0][0] <= deadline):
            self.now, action = self.actions.pop(0)
            action()
        elif deadline is not None:
            self.now = max(deadline, self.now)
        else:
            self.close()


class DecisionTests(unittest.TestCase):
    def exercise(self, app):
        summary = app.run(None, max_calls=0)
        self.assertEqual(summary["calls"], 0)
        self.assertEqual(replay.verify(*replay.snapshot(app)), summary)

    def test_whole_message(self):
        for letter, expected in (
            ("火情已核实过了，不必回复。", 1),
            ("设备接地问题已确认过，不用回复。", 1),
            ("不用处理。另一份原稿速来签收。", 1),
            ("你只是抄送。速来交接。", 1),
            ("昨天你让我核对的记录，我已经核对完了。", 0),
            ("送货已经签收，不用再处理。", 0),
            ("你只需知悉。", 0),
            ("联络员负责收货，你仅抄送，无需处理。", 0),
            ("联络员负责收货，你仅抄送，无需处理。现场还有未解除的风险。", 1),
            ("联络员负责收货，你仅抄送。你负责复核。", 1),
        ):
            with self.subTest(letter=letter):
                q, sent = Timeline(), []
                app = Session(q, "focus", track_mail=True, window=2, capture=True,
                              receiver=lambda n: sent.append(n) is None)
                q.actions = [(10, lambda: q.mailbox("desk").post("r", 1, letter, direct=True))]
                self.exercise(app)
                self.assertEqual(len([n for n in sent if n.kind == "push"]), expected)

    def follow(self, second, *, wait=1, queued=False, other=(), grant=True,
               first="预警 a <= 17 枚", foreign=False, during=False):
        q, checks = Timeline(), []
        person = MeterOwner(q, "local")
        another = MeterOwner(q, "editor")

        def gate(key, operation, level, reading):
            checks.append((q.now, key, operation, level))
            return grant or operation != "set" or q.now == 20

        def reply():
            (another if foreign else person).post(2, second)

        def receive(note):
            if during and note.kind == "control" and note.at == 20:
                reply()
            return True

        specs = {"a": MeterSpec("西台", "剩余铆钉", "枚", 86, 3, 5000),
                 "b": MeterSpec("东台", "剩余铆钉", "枚", 90, 5, 5000)}
        app = MeterSession(q, specs, warning_ranges={"a": (4, 80), "b": (6, 80)},
                           warning_gate=gate, receiver=receive, capture=True, on_chat_limit="report")

        def start():
            person.post(1, first)
            if queued:
                reply()

        q.actions.append((20, start))
        for i, rule in enumerate(other, 1):
            q.actions.append((20+i, lambda n=i, v=rule: another.post(n, v)))
        if not (queued or during):
            q.actions.append((20+wait, reply))
        q.actions.append((25+wait, lambda: MeterOwner(q, "view").post(1, "预警 a 查看")))
        self.exercise(app)
        return [level for _, key, op, level in checks if key == "a" and op == "show"][-1]

    def test_light_verb_and_relative_amount(self):
        from eventlab.level_intent import resolve
        points = {"a": MeterSpec("西台", "剩余铆钉", "枚", 86, 3, 5000)}
        request = "请帮我把西台的个人预警调"
        self.assertEqual(resolve(request + "一下。", points).missing.point, "a")
        for suffix in ("一枚。", "低一枚。", "高一点。"):
            answer = resolve(request + suffix, points)
            self.assertIsNone(answer.proposal)
            self.assertIsNone(answer.missing)

    def test_scoped_revision(self):
        revise = "刚才那条改成低于10枚。"
        self.assertEqual(self.follow(revise), 9)
        self.assertEqual(self.follow(revise, wait=8, other=["预警 b <= 28 枚"]), 9)
        self.assertEqual(self.follow(revise, wait=8, other=["预警 a 撤销"]), None)
        for changed in (dict(queued=True), dict(during=True), dict(foreign=True), dict(wait=45000),
                        dict(grant=False), dict(wait=8, other=["预警 a <= 26 枚", "预警 a <= 17 枚"])):
            with self.subTest(changed=changed):
                self.assertEqual(self.follow(revise, **changed), 17)

    def test_bound_field_and_scope(self):
        self.assertEqual(self.follow("西台。", first="每次铆钉低于16枚都通知我。"), 15)
        self.assertEqual(self.follow("西台。", first="每次垫圈低于16枚都通知我。"), None)
        self.assertEqual(self.follow("把西台那条改成少于10枚铆钉才报。"), 9)
        for invalid in ("把东台那条改成少于9枚。", "把西台那条改成今晚少于10枚铆钉才报。",
                        "把西台那条改成少于10个才报。", "少于10枚。", "刚才那条改成多于8枚。"):
            self.assertEqual(self.follow(invalid), 17)

    def test_topic_cannot_select_a_shorter_word_or_different_audience(self):
        names = TopicNames(("s",), {"s": "集市周报"})
        active = (("s", "结算"),)
        for text in ("集市周报帮同事取消结算提醒。", "集市周报的结算单提醒取消吧。",
                     "集市周报的结算提醒明天取消。", "问 集市周报一提到开票就提醒我。"):
            mask = names.mask(text)
            response = review(names, names.subject(text, mask), text, mask, active)
            self.assertFalse(response and response.kind in ("unfollow", "follow"), text)
