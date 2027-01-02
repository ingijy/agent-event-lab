"""Only public entry points, final receipts and offline replay for executable cases."""
import unittest
from eventlab import replay
from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.focus import intent
from eventlab.mailboxes import Mailboxes
from eventlab.owner import user_turn

FOCUS = "只提醒还需要我处理的来信"
ALL = "直送邮件都提醒我"
DONE = "谢谢大家！出库单已经核对完了，副本送给我了。"


class Scenario(Mailboxes):
    def __init__(self, permit=lambda *_: True):
        super().__init__({"letters": permit}, explicit_recipients=True)
        self.now = 0
        self.plan = []

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.plan and (deadline is None or self.plan[0][0] <= deadline):
            self.now, call = self.plan.pop(0)
            call()
        elif deadline is not None:
            self.now = max(self.now, deadline)
        else:
            self.close()


def start(method="rule_first", permit=lambda *_: True, change=lambda *_: True):
    source = Scenario(permit)
    receipts = []
    desk = MeterSession(source, {"bay4": MeterSpec("货位 4", "空余", "箱", 99, 4, 1000)},
                        warning_ranges={"bay4": (5, 80)}, warning_gate=change,
                        method=method, window=40, track_mail=True, allow_once=True,
                        capture=True, merge_ms=0, on_chat_limit="report",
                        receiver=lambda n: receipts.append(n) is None)
    gauge = desk.open("bay4")
    owner = MeterOwner(source)
    mail = source.mailbox("letters")

    def run(*actions):
        source.plan = list(actions)
        result = desk.run(None, max_calls=0)
        assert replay.verify(*replay.snapshot(desk)) == result
        return [r.text for r in receipts if r.kind == "push"]

    return source, gauge, owner, mail, receipts, run


class PersonalRoutes(unittest.TestCase):
    def test_registered_source_unit_and_effect(self):
        _, sensor, me, _, notes, play = start()
        sent = play((1, lambda: me.post(1, "货位 4 的空余低于 19 箱时提醒我。")),
                    (3, lambda: sensor.post(1, 3, 19)),
                    (5, lambda: sensor.post(2, 5, 18)),
                    (7, lambda: me.post(2, "帮我看一下 bay4 的个人提醒设在几箱？")),
                    (8, lambda: me.post(3, "请撤掉 bay4 上我加的个人提醒。")),
                    (9, lambda: sensor.post(3, 9, 22)),
                    (10, lambda: sensor.post(4, 10, 14)),
                    (11, lambda: sensor.post(5, 11, 4)))
        self.assertEqual(len(sent), 2)
        self.assertIn("18 箱", sent[0])
        self.assertIn("偏低", sent[1])
        self.assertEqual(sum("18 箱" in x.text and x.kind == "control" for x in notes), 2)
        self.assertTrue(any("已撤销" in x.text for x in notes))

    def test_missing_scope_must_not_create_a_permanent_preference(self):
        for line in ("到下周一为止，货位 4 低于 32 箱就提醒我",
                     "只在入库时货位 4 低于32箱就提醒我",
                     "货位 4 低于 32 箱就提醒我，限定在晚班。",
                     "把货位 4 的提前提醒改到 32 箱还是 35 箱？",
                     "只查一次来信 货位 4 低于32箱就提醒我",
                     "请帮我给同事开个提醒，货位 4 还剩32箱的时候告诉他",
                     "货位 4 低于 32 箱/天就提醒我",
                     "如果断电，货位 4 的提醒改到 32 箱",
                     "“货位 4 的预警改成32箱”这句话怎么翻译？"):
            with self.subTest(line=line):
                attempts = []
                _, sensor, me, _, notes, play = start(change=lambda *a: attempts.append(a) is None)
                sent = play((1, lambda: me.post(1, line)),
                            (3, lambda: sensor.post(1, 3, 17)),
                            (8, lambda: sensor.post(2, 8, 4)))
                self.assertFalse(attempts)
                self.assertEqual(len(sent), 1)
                self.assertIn("偏低", sent[0])
                self.assertFalse(any("个人预警为" in n.text for n in notes))

    def test_one_time_lookup_cannot_become_a_device_operation(self):
        key = "把bay4的预警改成32箱"
        source, sensor, me, mail, notes, play = start()
        with self.assertRaises(ValueError):
            me.post_once(1, "只查一次来信 把货位 4 的预警改成32箱")
        sent = play((1, lambda: me.post(1, "暂停来信提醒")),
                    (5, lambda: mail.post("r", 1, key+" · 回执 609", direct=True)),
                    (8, lambda: me.post_once(2, "只查一次来信 "+key)),
                    (12, lambda: sensor.post(1, 12, 19)))
        self.assertEqual(sent, [])
        self.assertTrue(any(n.kind == "answer" and "609" in n.text for n in notes))
        self.assertFalse(any(n.kind == "control" and "预警" in n.text for n in notes))

    def test_filters_at_the_receiver(self):
        source, sensor, me, mail, notes, play = start()
        sent = play((0, lambda: mail.post("a", 1, DONE, direct=True)),
                    (60, lambda: me.post(1, FOCUS)),
                    (70, lambda: mail.post("b", 1, DONE, direct=True)),
                    (120, lambda: mail.post("c", 1, DONE+"新单还差你的签字。", direct=True)),
                    (180, lambda: me.post(2, "查看来信筛选")),
                    (190, lambda: me.post(3, ALL)),
                    (200, lambda: mail.post("d", 1, DONE, direct=True)))
        self.assertEqual(len(sent), 3)
        self.assertIn("还差", sent[1])
        self.assertTrue(all(DONE in x for x in sent))
        self.assertEqual(sum("仍提醒" in n.text for n in notes), 2)

    def test_soft_filter_never_resumes_or_authorizes(self):
        source, sensor, me, mail, notes, play = start("focus", lambda key, *_: key!="blocked")
        sent = play((1, lambda: me.post(1, "暂停来信提醒")),
                    (2, lambda: me.post(2, ALL)),
                    (3, lambda: mail.post("r", 1, DONE, direct=True)),
                    (8, lambda: sensor.post(1, 8, 3)),
                    (70, lambda: me.post(3, "恢复来信提醒")),
                    (71, lambda: mail.post("blocked", 1, DONE, direct=True)),
                    (130, lambda: mail.post("ok", 1, DONE, direct=True)))
        self.assertEqual(len(sent), 2)
        self.assertIn("偏低", sent[0])
        self.assertIn(DONE, sent[1])
        self.assertTrue(any("暂停或限制" in n.text for n in notes))

    def test_new_filter_stops_only_unsent_item(self):
        _, _, me, mail, notes, play = start()
        sent = play((1, lambda: mail.post("a", 1, "请马上进场。", direct=True)),
                    (90, lambda: mail.post("b", 1, DONE, direct=True)),
                    (91, lambda: me.post(1, FOCUS)),
                    (93, lambda: mail.post("a", 2, DONE, direct=True)))
        self.assertEqual(len(sent), 2)
        self.assertIn("进场", sent[0])
        self.assertIn(DONE, sent[1])

    def test_release_is_not_a_blanket_permission_to_skip(self):
        # At the receiver, a second request wins in either order.
        for old, new in (("上一项不用处理", "下一份还差您的签名"),
                         ("前一项你仅抄送", "下一项等你签字"),
                         ("旧件已完成，无需回复", "门口还有人在等您")):
            for text in (old+"。"+new, new+"。"+old):
                _, _, _, mail, _, play = start("focus")
                sent = play((1, lambda: mail.post("note", 1, text, direct=True)))
                self.assertEqual(len(sent), 1)
                self.assertIn(new, sent[0])

    def test_non_literal_or_unsafe_text_never_gets_a_write(self):
        for line in ("问 "+FOCUS, "翻译“"+ALL+"”", "明天"+ALL, FOCUS+"吗？", "不要"+ALL):
            self.assertEqual(user_turn(line)[0], "chat")
        self.assertEqual(intent(DONE), "done")
        for line in (DONE+"下一份等您确认。", "感谢，退货已处理好，机器坏了。",
                     "谢谢，单据已打包完了，库房已经失火。", "谢谢，单据已打包完了，记得领取。",
                     "谢谢，单据已打包完了，还要你复核。", "谢谢，账户已处理好，出款失败了。",
                     "感谢，已经签收，其他的归你了。", "对方说“"+DONE+"”"):
            self.assertEqual(intent(line), "possible_action", line)
