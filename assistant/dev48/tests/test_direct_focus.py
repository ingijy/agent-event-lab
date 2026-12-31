"""User-visible routing, independent of the demo, on synthetic sources."""
import unittest

from eventlab.facts import Feed, Watch
from eventlab.hub import EventHub
from eventlab.integrated import IntegratedSession
from eventlab.level_intent import resolve
from eventlab.meters import MeterSpec
from eventlab.topic_intent import TopicNames
from eventlab.topic_rule import direct
from eventlab.warning_text import WarningRequest


class RuleTests(unittest.TestCase):
    def test_scope_and_current_settings(self):
        meters = {"kit": MeterSpec("皮球筐", "数量", "只", 99, 3, 10000)}
        for text, op, limit in (
            ("从今天起，皮球筐的余球少于21只时都通知我。", "set", 20),
            ("今后 kit 低于16只就提醒我，谢谢。", "set", 15),
            ("麻烦把皮球筐的个人预警改为剩余不超过24只就喊我。", "set", 24),
            ("皮球筐我以前设的预警条件是什么？", "show", None),
            ("我上次在皮球筐定的是剩几只就叫我来着？", "show", None),
            ("取消 kit 的余球提醒，谢谢。", "clear", None),
        ):
            with self.subTest(text=text):
                self.assertEqual(resolve(text, meters).proposal, WarningRequest(op, "kit", limit))

        for text in ("我以前让你给皮球筐设低于20只的提醒。",
                     "查看同事以前设的皮球筐提醒。", "查查皮球筐的历史提醒。",
                     "皮球筐的余球少于11只时都通知他们。", "每周二以后，皮球筐少于11只就提醒我。",
                     "今后只在退场时，皮球筐少于11只就提醒我。", "帮我把皮球筐提醒改到15只，谢谢，暂时。",
                     "从今天起，皮球筐能卖的球不到11只就通知我。", "今后 kit 余球低于四只时，只发一次提醒。",
                     "今后皮球筐的余盘不超过16只就提醒我。", "我给皮球筐设的是几只？取消提醒。",
                     "皮球筐的提醒我设的数是多少？发给同事。"):
            with self.subTest(text=text):
                result = resolve(text, meters)
                self.assertIsNone(result.proposal)
                self.assertIsNone(result.missing)

    def test_purpose_can_clarify_but_never_authorize(self):
        points = {"a": MeterSpec("仓位", "空余", "箱", 180, 3, 10000)}
        clarification = resolve("空余低于30箱时通知我，以免装不下。", points)
        self.assertIsNone(clarification.proposal)
        self.assertEqual(clarification.missing.field, "空余")
        self.assertEqual(clarification.missing.bound.number, 30)
        self.assertTrue(clarification.missing.bound.strict)
        self.assertIn("还缺设备", clarification.issue)
        for suffix in ("免得明天来不及", "以免超过50箱", "以免小孙收到提醒", "以免别人看到",
                       "免得以后再提醒我", "以免仓位装不下", "避免打扰，限早班", "以免取消操作"):
            decision = resolve("空余低于30箱时通知我，" + suffix, points)
            self.assertIsNone(decision.proposal, suffix)
            self.assertIsNone(decision.missing, suffix)
        self.assertIsNone(resolve("仓位空余低于30箱时通知我，以免装不下。", points).proposal)

    def test_one_bound_term_one_owner_one_action(self):
        names = TopicNames(("pool", "desk"), {"pool": "轮渡", "desk": "前台"})
        for text, topic, action in (
            ("轮渡一提到「船期」就告诉我。", "船期", "follow"),
            ("从今天起，轮渡里面出现“水位”时，记得通知我。", "水位", "follow"),
            ('请帮我留意 pool 的 "A-71 return"。', "A-71 return", "follow"),
            ("轮渡的「船期」以后不用再提醒我了", "船期", "unfollow"),
            ("轮渡有“乘船”时就别叫我了。", "乘船", "unfollow"),
            ("请停止关注轮渡里的“余票”", "余票", "unfollow"),
        ):
            with self.subTest(text=text):
                self.assertEqual(direct(names, text, {"pool"}), (action, "pool", topic))
                self.assertIsNone(direct(names, text, {"desk"}))
        for text in ("轮渡有“到达”和“离开”就提醒我", "轮渡有“过江”就提醒我，限今晚",
                     "只在明天，轮渡有“过江”就提醒我", "那句轮渡有“渡口”就喊我是什么意思",
                     "前台或轮渡有“过江”就通知我", "轮渡有“过江”就通知我吗？",
                     "前台说轮渡有“过江”就告诉我", "帮我取消关注轮渡的“过江”并改成“靠岸”",
                     "轮渡有“过江”就通知你", "轮渡有“过江”就别忘记通知我", "轮渡有“过江”就不要不通知我",
                     "轮渡有“过江”就通知我和家人", "轮渡有“过江”就通知我，其他消息都静音",
                     "轮渡有“过江”就通知我一次", "轮渡有过江就通知我", "问 轮渡有“过江”就通知我"):
            self.assertIsNone(direct(names, text, {"pool"}), text)

    def run_plan(self, lines, *, opt=True, route="notify", participants=None, decline=False,
                 body="闸口有动态，详见 R-2。"):
        row = dict(version=1, text=body)
        if participants is not None:
            row.update(participants=participants, copies=["me"])
        grants = {"read", "push", "invalidate"}
        feed = Feed(lambda k: row,
                    lambda u, k, v, p: u == "me" and v == row["version"] and p in grants,
                    columns={k: k for k in row})
        notes = []
        hub = EventHub("me", {"dock": feed})
        session = IntegratedSession(hub, source_labels={"dock": "值班报"},
                                    instant_topics=("dock",) if opt else (),
                                    receiver=lambda n: notes.append(n) or True,
                                    on_chat_limit="report", window=16)
        try:
            for i, line in enumerate(lines, 1):
                session.owner.submit(i, line)
            port = hub.port("dock")
            port.notify("r") if route == "notify" else port.refresh(["r"])
            if decline:
                grants.clear()
        finally:
            hub.close()
        result = session.run(None, max_calls=0)
        self.assertEqual(result["calls"], 0)
        return session.topics, [n.text for n in notes if n.kind == "push"], notes

    def test_next_item_and_revocation(self):
        add = "从现在起，值班报里提到「闸口」就通知我。"
        drop = "值班报的“闸口”不用再通知我了。"
        for path in ("notify", "refresh"):
            for lines, expected in (([add], True), ([add, add], True), ([add, drop], False),
                                    ([add, drop, "撤销关注操作"], True),
                                    ([add, "撤销关注操作"], False), ([drop], False)):
                current, pushes, notes = self.run_plan(lines, route=path)
                self.assertEqual(current, (("dock", "闸口"),) if expected else ())
                self.assertEqual(len(pushes), int(expected), notes)
                if expected:
                    self.assertIn("闸口有动态", pushes[0])
                    self.assertIn("经办人未核实", pushes[0])
            for opts in (dict(decline=True), dict(participants=["someone"]),
                         dict(body="码头启用另一条航线。")):
                current, pushes, notes = self.run_plan([add], route=path, **opts)
                self.assertTrue(current)
                self.assertFalse(pushes)
            for lines, opts in (([add], dict(opt=False)), ([], dict(body=add)),
                                (["问 " + add], {}), (["明天值班报有“闸口”就通知我"], {})):
                result = self.run_plan(lines, route=path, **opts)
                self.assertEqual(result[:2], ((), []), result[2])

    def test_only_non_measurement_projected_sources_are_eligible(self):
        hub = EventHub("me", {"n": Feed(lambda key: None, lambda *a: False)},
                       watches={"n": Watch("<", 2, "液位")})
        try:
            for source in (("n",), ("not-registered",)):
                with self.assertRaises(ValueError):
                    IntegratedSession(hub, instant_topics=source, receiver=lambda n: True)
            with self.assertRaises(TypeError):
                IntegratedSession(hub, instant_topics="n", receiver=lambda n: True)
        finally:
            hub.close()
