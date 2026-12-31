"""Unittest draft for the isolated parser. No model, clock or receiver."""
from dataclasses import dataclass
from types import MappingProxyType
import unittest

from eventlab.warning_text import WarningRequest, is_warning_request, parse_warning


@dataclass(frozen=True)
class Point:
    name: str
    field: str
    unit: str
    maximum: int

    @property
    def low(self):
        raise AssertionError("A personal request cannot read a source threshold")


POINTS = MappingProxyType({
    "a": Point("导览台", "余量", "格", 100),
    "b": Point("仓区 7", "可用空间", "GiB", 8192),
    "c": Point("外场", "剩余时长", "小时", 72),
})


class WarningTextTest(unittest.TestCase):
    def result(self, line, expected, specs=POINTS):
        with self.subTest(line=line):
            self.assertIs(is_warning_request(line), expected is not None)
            self.assertEqual(parse_warning(line, specs), expected)

    def test_owner_actions(self):
        for line in ("导览台余量降到24格就提前提醒我", "请导览台的余量不超过 24 格时提醒我。",
                     "把导览台的预警改成24格", "预警 a <= 24 格", "预警 a ≤ 24 格"):
            self.result(line, WarningRequest("set", "a", 24))
        self.result("把导览台的预警改成18格", WarningRequest("set", "a", 18))
        for line in ("撤销导览台的提前提醒", "请取消导览台个人预警。", "预警 a 撤销"):
            self.result(line, WarningRequest("clear", "a"))
        for line in ("导览台的预警是多少？", "查看导览台的提前提醒", "预警 a 查看"):
            self.result(line, WarningRequest("show", "a"))

    def test_integer_boundaries(self):
        for bound in (1, 24, 100):
            for word in ("低于", "小于", "<", "不超过", "降到", "降至", "≤", "<="):
                expected = bound - 1 if word in ("低于", "小于", "<") else bound
                self.result(f"导览台余量{word}{bound}格就提前提醒我",
                            WarningRequest("set", "a", expected))
        self.result("预警 a < 1 格", WarningRequest("set", "a", 0))
        self.result("导览台不超过0格时提醒我", WarningRequest("set", "a", 0))
        self.result("仓区 7的可用空间低于128 GiB时提醒我", WarningRequest("set", "b", 127))
        self.result("外场剩余时长降到3小时就提醒我", WarningRequest("set", "c", 3))

    def test_non_commands(self):
        for line in (None, 0, "", "导览台余量是多少？", "查设备 导览台", "导览台24格",
                     "请暂停来信提醒", "恢复设备关注", "关闭设备关注", "只关注设备 导览台",
                     "/停", "/开", "/查", "暂停所有提醒", "只提醒设备异常",
                     "什么是预警？", "问 把导览台的预警改成18格", "解释预警的作用", "明天8点提前提醒我",
                     "请翻译‘导览台余量低于10格就提醒我’", "今天有大风预警吗？"):
            self.result(line, None)

    def test_do_not_silently_rewrite(self):
        for line in ("预警 a 24 格", "预警 a <= 24", "预警 a <= -1 格", "预警 a <= 1.5 格",
                     "预警 a < 0 格", "预警 a <= 101 格", "导览台降到24就提前提醒我", "导览台24格就提前提醒我",
                     "导览台降到24升就提前提醒我", "仓区 7低于100GIB时提醒我",
                     "把导览台的预警改成18", "导览台高于24格提醒我", "撤销无名台的预警",
                     "撤销导览台和外场的预警", "导览台可用空间降到24格就提前提醒我",
                     "如果导览台低于20格就提醒我", "请不要撤销导览台的预警",
                     "他说把导览台的预警改成18格", "“撤销导览台的预警”",
                     "撤销导览台预警？", "能否把导览台的预警改成18格",
                     "把导览台的预警改成18格吗", "导览台余量降到24格就提前提醒我？",
                     "预警 a <= 24 格，撤销外场预警", "预警 a <= 24 格 /开",
                     "导览台低于20格或超过40格提醒我", "预警 a <= 10 格或15格"):
            self.result(line, WarningRequest("clarify"))

    def test_never_use_units_or_longest_names_to_pick_a_target(self):
        for other in (Point("导览台", "余量", "升", 70), Point("导览台余量", "库存", "格", 40)):
            specs = dict(POINTS, d=other)
            self.result("导览台余量低于24格提醒我", WarningRequest("clarify"), specs)
            self.result("预警 a < 24 格", WarningRequest("set", "a", 23), specs)
        specs = dict(POINTS, d=Point("导览台和外场", "库存", "格", 40))
        self.result("撤销导览台和外场的预警", WarningRequest("clarify"), specs)


if __name__ == "__main__":
    unittest.main()
