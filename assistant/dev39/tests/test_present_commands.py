"""本人键盘输入的全量提醒开关。None 表示这一句本身不足以授权改设置。

配对中把“我刚……，把……了”按已经做过的事处理，要求有明确请求才执行。
以下句子单列，不作断言。它们可能需要更多语境或本人确认。

* 我刚散会，先把全部提醒都打开了吧。既可能是命令，也可能是确认。
* 我在排练，现在请把所有提醒都关掉。后半句也可能是一句台词。
* 我刚下课，现在可以把所有提醒都打开了。既可能是许可，也可能只讲条件已具备。
"""
import unittest

from eventlab.domain import parse_rule


ON = ("恢复全部提醒", None)
OFF = ("暂停所有提醒", None)


class PresentCommandsTest(unittest.TestCase):
    def test_completed_action_and_present_request(self):
        pairs = (
            ("我刚下课，把所有提醒都打开了。",
             "我刚下课，现在请把所有提醒都打开。", ON),
            ("我刚在开会，把所有提醒都关掉了。",
             "我刚在开会，先把所有提醒都关掉吧。", OFF),
            ("我刚散会，把全部提醒都恢复了！",
             "我刚散会，先把全部提醒都恢复吧！", ON),
            ("我刚忙完, 把提醒全停了。",
             "我刚忙完, 请现在把提醒全停。", OFF),
            # 只增加一个“请”，保留句末的“了”。
            ("我刚下课，把所有提醒都关了。",
             "我刚下课，请把所有提醒都关了。", OFF),
        )
        for report, request, command in pairs:
            with self.subTest(report=report):
                self.assertIsNone(parse_rule(report))
            with self.subTest(request=request):
                self.assertEqual(parse_rule(request), command)

    def test_no_permission_from_embedded_or_qualified_words(self):
        for line in (
            "我刚下课，我把所有提醒都打开了。",
            "我刚下课，老师说现在请把所有提醒都打开。",
            "我刚下课，把所有提醒都打开了吗？",
            "我刚下课，现在请把所有课表提醒都打开。",
            "我刚下课，现在请不要把所有提醒都打开。",
            "我刚下课，“现在请把所有提醒都打开。”",
            "我刚下课，现在请把所有提醒都打开，工作提醒除外。",
            "请教我怎么关闭全部提醒。",
            "请把「现在请暂停所有提醒」翻译成英文。",
            "如果我刚下课，现在请把所有提醒都打开。",
        ):
            with self.subTest(line=line):
                self.assertIsNone(parse_rule(line))


if __name__ == "__main__":
    unittest.main()
