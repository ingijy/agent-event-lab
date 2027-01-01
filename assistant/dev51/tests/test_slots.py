"""Engineering regressions for one missing parameter, independent of the gate."""
import unittest

from eventlab.level_amount import Boundary
from eventlab.level_intent import Missing, bound_input, candidate, complete, resolve
from eventlab.meters import MeterSpec
from eventlab.warning_text import WarningRequest


class BoundSlots(unittest.TestCase):
    def setUp(self):
        # Two units and three fields. A unit never identifies a point.
        self.points = {
            "n7": MeterSpec("北廊 7", "储能", "千瓦时", 300, 7, 8000),
            "s4": MeterSpec("南廊 4", "供能", "千瓦时", 300, 8, 8000),
            "h": MeterSpec("顶层", "净空", "厘米", 80, 10, 8000),
        }

    def first(self, text):
        self.assertTrue(candidate(text), text)
        self.assertTrue(bound_input(text, self.points), text)
        return resolve(text, self.points)

    def reject(self, result):
        self.assertIsNone(result.proposal)
        self.assertIsNone(result.missing)
        self.assertIn("设置未变", result.issue)

    def test_direct_request_without_a_number_retains_only_the_point(self):
        for line in ("北廊 7 的储能，记得提醒我。", "给 n7 的储能设个提前提醒", "给北廊 7 设提醒",
                     "北廊 7 储能偏低的时候叫我。", "北廊 7 储能不足就通知我。",
                     "请帮我把北廊 7 的个人预警调一下。", "请给北廊 7 开个储能提醒。"):
            with self.subTest(line=line):
                r = self.first(line)
                self.assertIsNone(r.proposal)
                self.assertEqual(r.missing, Missing(point="n7"))
                for keyword in ("北廊 7", "储能", "千瓦时", "界限是低于", "界限是不超过", "45"):
                    self.assertIn(keyword, r.issue)
                for phrase, limit in (("低于", 21), ("不超过", 22)):
                    s = complete(r.missing, "界限是" + phrase + "二十二千瓦时。", self.points)
                    self.assertEqual(s.proposal, WarningRequest("set", "n7", limit))

    def test_even_a_unique_unit_needs_an_explicit_point(self):
        for phrase, strict in (("低于", True), ("不高于", False)):
            r = self.first("请在" + phrase + " ３５ 厘米时提醒我。")
            self.assertIsNone(r.proposal)
            self.assertEqual(r.missing, Missing(bound=Boundary(35, "厘米", strict)))
            for keyword in ("35", "厘米", "设备是", "不含等于" if strict else "含等于"):
                self.assertIn(keyword, r.issue)
            self.reject(complete(r.missing, "设备是北廊 7", self.points))
            s = complete(r.missing, "预警设备是顶层。", self.points)
            self.assertEqual(s.proposal, WarningRequest("set", "h", 35 - strict))

    def test_supplied_field_cannot_switch_to_another_with_the_same_unit(self):
        r = self.first("储能低于二十千瓦时就提醒我。")
        self.assertIsNone(r.proposal)
        self.assertIsNotNone(r.missing)
        self.assertIn("储能", r.issue)
        self.reject(complete(r.missing, "设备是南廊 4", self.points))
        self.reject(complete(r.missing, "设备是北廊 7 或南廊 4", self.points))
        self.assertEqual(complete(r.missing, "设备是n7", self.points).proposal,
                         WarningRequest("set", "n7", 19))

    def test_no_guessing_at_two_missing_or_a_bad_measurement(self):
        for line, reason in (
            ("请帮我设置一个个人预警。", "设备"),
            ("请帮我设置一个个人预警。", "界限"),
            ("请给顶层设个预警，低于20千瓦时提醒我。", "厘米"),
            ("顶层低于二十毫米就提醒我。", "厘米"),
            ("如果顶层低于20厘米就提醒我。", "假设"),
            ("顶层现在还剩20厘米。", "读数"),
        ):
            with self.subTest(line=line):
                r = self.first(line)
                self.reject(r)
                self.assertIn(reason, r.issue)

    def test_unsupported_scope_never_opens_a_continuation(self):
        for line in ("顶层的个人预警", "请给顶层设置供能提醒", "请给顶层设置备用空提醒",
                     "顶层低于20厘米时提醒我，再给", "帮我把顶层的提醒发给",
                     "请在顶层净空低于20厘米时提醒我补空", "帮我设个顶层提醒，只在晚班",
                     "储能低于20厘米就提醒我", "顶层低于20厘米/小时就提醒我",
                     "帮我把顶层低于20厘米或30厘米的提醒打开", "顶层低于20厘米及以下时提醒我",
                     "请把顶层预警改为低于0厘米", "请在低于81厘米时提醒我",
                     "请把顶层预警改到三点五厘米", "顶层高于20厘米时提醒我",
                     "别给顶层设提醒", "别人在顶层低于20厘米时提醒我",
                     "顶层净空不足时不要提醒我", "顶层净空偏低时叫我，限周日",
                     "给小王设置顶层的提醒", "请取消她的顶层提醒", "要是可以就帮我设顶层提醒",
                     "请查看同事的顶层预警", "请查顶层其他人的提醒", "查看并取消顶层预警",
                     "请给顶层和北廊 7 设提醒", "查看顶层过去一周的预警", "请替我提醒他顶层低于20厘米"):
            with self.subTest(line=line):
                self.reject(resolve(line, self.points))

    def test_operations_do_not_share_an_implicit_action(self):
        for line, request in (
            ("帮我看一下 n7 的个人提醒设在几千瓦时？", WarningRequest("show", "n7")),
            ("北廊 7 的个人提醒是多少？", WarningRequest("show", "n7")),
            ("请撤掉 n7 上我加的个人提醒。", WarningRequest("clear", "n7")),
            ("北廊 7 的储能一旦低于十二千瓦时就叫我。", WarningRequest("set", "n7", 11)),
            ("请把北廊 7 的个人预警改到十二千瓦时", WarningRequest("set", "n7", 12)),
            ("预警 n7 <= 12 千瓦时", WarningRequest("set", "n7", 12)),
        ):
            with self.subTest(line=line):
                r = self.first(line)
                self.assertIsNone(r.missing)
                self.assertEqual(r.proposal, request)

    def test_invalid_reply_never_rearms_a_gap(self):
        gap = self.first("请给顶层设个净空提醒").missing
        self.assertIsNotNone(gap)
        for line in ("设备是顶层", "界限是20厘米", "界限是低于20米", "界限是低于20厘米，只在晚上",
                     "界限是低于20厘米，提醒他", "界限是低于二十到三十厘米", "确定", "界限是低于81厘米"):
            with self.subTest(line=line):
                self.reject(complete(gap, line, self.points))
        self.reject(complete(None, "界限是低于20厘米", self.points))

    def test_literal_questions_are_not_claimed(self):
        for line in ("问 顶层的净空低于20厘米时提醒我", "请翻译顶层的个人预警",
                     "怎么给顶层设个预警", "查设备 顶层", "明天提醒我带伞"):
            self.assertFalse(bound_input(line, self.points), line)


if __name__ == "__main__":
    unittest.main()
