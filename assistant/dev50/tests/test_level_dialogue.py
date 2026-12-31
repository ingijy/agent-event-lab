"""A spoken change is effective only through a host-bound, confirmed owner turn."""
import unittest

from eventlab.devices import MeterOwner, MeterSpec
from eventlab.level_intent import resolve
from test_personal_routes import start


class FollowThrough(unittest.TestCase):
    def test_equivalent_units_and_natural_boundaries(self):
        source = {"p": MeterSpec("备用舱", "电压", "伏", 2500, 8, 10000)}
        for spec, wanted in (
            ("能帮我把备用舱的预警调到二十二伏吗？", 22),
            ("备用舱低于 １８ 伏时，麻烦叫我一声。", 17),
            ("备用舱的电压一旦少于一百零五伏就叫我。", 104),
            ("以后备用舱剩两百一十伏及以下时能不能提醒我？", 210),
            ("提醒我一下，备用舱电压低于一千零一伏时。", 1000),
            ("请把备用舱的预警改到一千二百零三伏", 1203),
        ):
            with self.subTest(spec=spec):
                req = resolve(spec, source).proposal
                self.assertIsNotNone(req)
                self.assertEqual((req.action, req.alias, req.limit), ("set", "p", wanted))
        for word in ("一百二", "两十", "廿", "大约十", "十一二", "十十", "一零二", "零六", "三点一",
                     "一百零", "一千一", "一百零五十", "二到三", "１２到１３", "二十 3", "一百-1"):
            with self.subTest(number=word):
                self.assertIsNone(resolve("备用舱低于"+word+"伏时提醒我", source).proposal)

    def test_missing_device_then_registered_choice_with_intervening_external_events(self):
        source, sensor, me, mail, notes, play = start()
        sent = play((1, lambda: me.post(1, "请在低于 １９ 箱时提醒我。")),
                    (2, lambda: mail.post("a", 1, "设备是货位 4", direct=False)),
                    (3, lambda: sensor.post(1, 3, 18)),
                    (5, lambda: me.post(2, "设备是货位 4。")),
                    (7, lambda: sensor.post(2, 7, 19)),
                    (9, lambda: sensor.post(3, 9, 18)),
                    (12, lambda: sensor.post(4, 12, 4)))
        self.assertIn("设备是", notes[0].text)
        self.assertIn("设置未变", notes[0].text)
        self.assertIn("18 箱", notes[1].text)
        self.assertEqual([n.origin for n in notes if n.kind == "control"], [("manual", 1), ("manual", 2)])
        self.assertEqual([n.at for n in notes if n.kind == "push"], [9, 12])
        self.assertEqual(len(sent), 2)

    def test_missing_threshold_and_clear(self):
        _, meter, me, _, notes, play = start()
        sent = play((1, lambda: me.post(1, "麻烦给货位 4 设置个个人预警。")),
                    (3, lambda: me.post(2, "界限是低于二十箱。")),
                    (5, lambda: meter.post(1, 5, 19)),
                    (8, lambda: me.post(3, "货位 4 上我订的那个提醒，不再需要了。")),
                    (9, lambda: meter.post(2, 9, 25)),
                    (12, lambda: meter.post(3, 12, 17)),
                    (14, lambda: meter.post(4, 14, 4)))
        self.assertEqual([n.at for n in notes if n.kind == "push"], [5, 14])
        self.assertIn("界限是", notes[0].text)
        self.assertIn("已撤销", notes[3].text)
        self.assertEqual(len(sent), 2)

    def test_no_transfer_no_rebinding_no_stale_replay(self):
        for issue in ("different_user_port", "expired", "conversation", "new_request",
                      "bad_point", "bad_unit", "uncertain", "gap", "wrong_slot", "prequeued", "late_grant"):
            with self.subTest(issue=issue):
                calls = []
                def gate(*args):
                    calls.append(args[:3])
                    return False
                box, meter, me, _, notes, play = start(change=gate)
                person = MeterOwner(box, "other") if issue=="different_user_port" else me
                initial = "给我改到剩 21 箱就提醒。"
                answer = "设备是货位 4"
                if issue=="bad_point": answer = "设备是货位 4 和另一个"
                if issue=="bad_unit": initial = "低于21箱/秒就提醒我"
                if issue=="uncertain": initial = "如果今天断电，低于 21 箱时提醒我。"
                if issue=="wrong_slot": answer = "界限是低于七箱"
                at = 45001 if issue=="expired" else 3
                plan = [(1, lambda: me.post(1, initial))]
                if issue=="prequeued":
                    plan = [(1, lambda: (me.post(1, initial), me.post(2, answer)))]
                else:
                    if issue in ("conversation", "new_request"):
                        plan.append((2, lambda: me.post(2, "查看设备关注" if issue=="conversation"
                                                        else "取消货位 4 的个人预警")))
                    seq = 3 if len(plan)>1 or issue=="gap" else 2
                    plan.append((at, lambda: person.post(seq, answer)))
                plan.extend([(at+2, lambda: me.post(4, "设备是货位 4")),
                             (at+4, lambda: meter.post(1, at+4, 16)),
                             (at+8, lambda: meter.post(2, at+8, 4))])
                sent = play(*plan)
                self.assertEqual(calls, [("bay4","set",21)] if issue=="late_grant" else [])
                self.assertEqual(len(sent), 1)
                self.assertIn("偏低", sent[0])

    def test_literal_and_scope_do_not_become_new_writes(self):
        for text in ("我的同事问我能不能给货位 4 改到十箱就提醒我。",
                     "你先记下，货位 4 低于十箱时提醒我。", "上个班的人说货位 4 低于十箱就通知我。",
                     "给我设一个预警，货位 4 少于十箱，限今晚。", "帮我改为货位 4 低于十箱时通知小钱。",
                     "货位 4 现在还剩十箱。", "请把货位 4 刚才那条预警撤回。",
                     "假如货位 4 低于十箱就通知我", "货位 4 就剩十箱，提醒我是不是不合适？",
                     "请在货位 4 的空余低于十箱时别再提醒我。", "货位 4 少于十箱时再通知我一次。"):
            with self.subTest(text=text):
                calls = []
                _, _, me, _, notes, play = start(change=lambda *x: calls.append(x) is None)
                play((1, lambda: me.post(1, text)), (8, lambda: me.post(2, "界限是低于20箱")))
                self.assertFalse(calls)
                self.assertFalse(any("已撤销" in n.text for n in notes))
