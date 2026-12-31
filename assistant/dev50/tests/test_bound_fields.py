"""Exercise the same operation with different, previously unbound inventory names."""
import unittest
from eventlab.level_intent import complete, resolve, short_reply
from eventlab.meters import MeterSpec
from eventlab.warning_text import WarningRequest


class FieldResolution(unittest.TestCase):
    @staticmethod
    def specs(title, unit):
        return {k: MeterSpec(name, title, unit, 85, 2, 9000)
                for k, name in (("a1", "晨班柜"), ("b1", "夜班柜"))}

    def test_measure_is_part_of_the_registry(self):
        for noun, unit in (("布卷", "匹"), ("焊条", "根"), ("档案夹", "只"), ("空票", "张")):
            for field in ("剩余" + noun, noun + "余量"):
                points = self.specs(field, unit)
                for term in (noun, field):
                    with self.subTest(field=field, term=term):
                        request = f"晨班柜的{term}少于12{unit}时提醒我。"
                        self.assertEqual(resolve(request, points).proposal, WarningRequest("set", "a1", 11))
                        cancel = f"请取消夜班柜的{term}不足提醒。"
                        self.assertEqual(resolve(cancel, points).proposal, WarningRequest("clear", "b1"))
                        name = resolve(f"以后{term}不超过12{unit}时都提醒我。", points)
                        self.assertIsNone(name.proposal)
                        self.assertEqual(name.missing.field, field)
                        self.assertEqual(complete(name.missing, "设备是晨班柜", points).proposal,
                                         WarningRequest("set", "a1", 12))

    def test_unidentified_requirement_is_not_an_alias(self):
        points = self.specs("剩余布卷", "匹")
        for request in ("晨班柜的围巾少于12匹时提醒我。", "晨班柜的布卷或样布少于12匹时提醒我。",
                        "晨班柜的布卷少于12米时提醒我。", "晨班柜布卷低于12匹或超过80匹都提醒我。",
                        "晨班柜的布卷不足提醒先不要取消。", "晨班柜的布卷不超过9匹时提醒同事。",
                        "今天晨班柜的布卷少于12匹时提醒我。", "刚刚晨班柜的布卷低于12匹了。",
                        "晨班柜的布卷少于12匹时提醒我，周末除外。", "夜班柜的布卷提醒取消还是不取消？",
                        "晨班柜换成夜班柜，布卷低于12匹时提醒我。"):
            with self.subTest(request=request):
                self.assertIsNone(resolve(request, points).proposal)

    def test_reply_needs_one_exact_label(self):
        names = {"晨班柜", "夜班柜", "a1", "b1"}
        for text in ("晨班柜。", "我说的是晨班柜。"):
            self.assertEqual(short_reply(text, names, None), "设备是晨班柜")
        for text in ("他说的是晨班柜。", "我没说是晨班柜", "不管晨班柜。", "晨班柜吗？", "晨班柜和夜班柜。"):
            self.assertIsNone(short_reply(text, names, None))
        self.assertIsNone(short_reply("我说的是晨班柜。", names, ("剩余布卷", "匹")))
