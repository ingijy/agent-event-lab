"""Public catalogue only. No record values, no model and no device access."""
import unittest

from eventlab.reading_intent import ReadingRequest, reading_request


class ReadingIntentTest(unittest.TestCase):
    captions = ("北棚水箱余量（L）", "北棚水箱温度（℃）", "南棚水箱温度（℃）",
                "施肥泵转速（转/分）", "循环扇电量（%）", "苗盘余格（格）")

    def check_lines(self, expected, *texts):
        for text in texts:
            with self.subTest(text=text):
                self.assertEqual(reading_request(text, self.captions), expected)

    def test_current(self):
        self.check_lines(ReadingRequest(1), "北棚水箱还剩几升？", "北棚水箱余量是多少？",
                         "请问，北棚水箱的余量现在还有多少L？", "北棚水箱余量（L）读数")
        self.check_lines(ReadingRequest(2), "现在北棚水箱几度？", "北棚水箱的温度是几摄氏度？")
        self.check_lines(ReadingRequest(3), "南棚水箱温度当前是多少", "南棚水箱温度的读数呢？")
        self.check_lines(ReadingRequest(4), "施肥泵有多少转/分？",
                         "查一下施肥泵转速的数值", "施肥泵现在的转速是多少？")
        self.check_lines(ReadingRequest(5), "循环扇的电量还有多少？", "循环扇电量剩下百分之几？")
        self.check_lines(ReadingRequest(6), "苗盘还剩多少？", "苗盘还有几格？")

    def test_choice(self):
        self.check_lines(ReadingRequest(None, (1, 2)), "北棚水箱的读数", "北棚水箱还有多少？")
        self.check_lines(ReadingRequest(None, (2,)), "北棚水箱温度是多少升？")
        self.check_lines(ReadingRequest(None, tuple(range(1, 7))), "查读数", "M9", "查读数 0")
        self.assertEqual(reading_request("回水池水位多少？", ("回水池水位（米）",) * 2),
                         ReadingRequest(None, (1, 2)))

    def test_number(self):
        self.check_lines(ReadingRequest(2), "M2", "查读数 2", "查读数 M2")
        for line in ("查读数", "M2", "查读数 2", "北棚水箱还剩几升？"):
            self.assertIsNone(reading_request(line, ()))

    def test_leave_alone(self):
        self.check_lines(None, "2", "问 北棚水箱余量多少？", "撤销事项设置", "暂停事项提醒", "/停",
                         "读取来信 M2", "减小北棚水箱温度", "监测设置", "取消北棚水箱温度提醒",
                         "“北棚水箱余量多少？”", "交班简报写着北棚水箱余量多少？", "读数有什么用？",
                         "北棚水箱余量明天能有多少？", "预测北棚水箱余量多少", "昨天的北棚水箱余量是多少？",
                         "北棚水箱还剩多少天会空？", "北棚水箱温度比昨天高几度？", "北棚水箱温度的下限是多少？",
                         "北棚水箱余量多少，顺便把提醒关了", "别查北棚水箱余量多少", "查读数 2 并关闭提醒",
                         "北棚水箱余量和南棚水箱温度各是多少？", "现在有多少升？", "苗盘还剩多少张照片？",
                         "M2 昨天读数", "查读数 2\n/开")

    def test_catalogue_identity(self):
        self.assertIsNone(reading_request("P1现在几度？", ("P10温度（℃）",)))
        self.assertEqual(reading_request("机组功率多少mW？", ("机组功率（MW）", "机组功率（mW）")),
                         ReadingRequest(2))
        self.assertEqual(reading_request("施肥泵转速多少？", self.captions[::-1]), ReadingRequest(3))

    def test_missing_qualifier(self):
        for question, caption in (("储斗还剩几千克？", "储斗已用量（kg）"),
                                  ("储斗还剩几千克？", "储斗余量下限（kg）"),
                                  ("机棚的读数", "机棚南排温度（℃）"),
                                  ("风机多少瓦", "风机用电限额（瓦）")):
            self.assertEqual(reading_request(question, (caption,)), ReadingRequest(None, (1,)))
        pair = ("储斗已用量（kg）", "储斗余量（kg）")
        self.assertEqual(reading_request("储斗还剩几千克？", pair), ReadingRequest(None, (1, 2)))
        self.assertEqual(reading_request("储斗余量多少千克？", pair), ReadingRequest(2))
        self.assertEqual(reading_request("储斗还剩几千克？", pair[1:]), ReadingRequest(1))


if __name__ == "__main__":
    unittest.main()
