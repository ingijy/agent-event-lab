"""Development pairs for the mixed-order check, separate from new activities."""
import unittest

from lab.mixed_guard import REFERENCE, REPORT, mixed_reason


class TestMixedGuard(unittest.TestCase):
    def test_location_source_and_copy_are_not_the_actor(self):
        for a, b in (("美术师", "道具师"), ("道具师", "美术师")):
            for text in (
                f"{a}去{b}那里领箱子。",
                f"请{a}到{b}处取一份清单。",
                f"麻烦{a}找{b}拿清单。",
                f"{a}把{b}提供的资料转给剧组。",
                f"{a}在{b}的办公室门口贴告示。",
                f"{a}把样品放到{b}的工作台。",
                f"{a}修改颜色,抄送{b}。",
            ):
                with self.subTest(text=text):
                    self.assertEqual(mixed_reason(b, text, a), REFERENCE)
                    self.assertIsNone(mixed_reason(a, text, b))
                    for tail in (f"，{b}先开门。", "，收到请确认。", "，两人一起登记。"):
                        self.assertIsNone(mixed_reason(b, text[:-1] + tail, a))

    def test_the_source_and_collector_have_separate_reasons(self):
        text = "美术师从道具师那儿取回了昨天的清单。"
        self.assertEqual(mixed_reason("道具师", text, "美术师"), REFERENCE)
        self.assertEqual(mixed_reason("美术师", text, "道具师"), REPORT)
        active = "美术师从道具师那儿取清单。"
        self.assertEqual(mixed_reason("道具师", active, "美术师"), REFERENCE)
        self.assertIsNone(mixed_reason("美术师", active, "道具师"))

    def test_joint_status_and_thanks(self):
        for text in ("美术师和道具师都核对过了。", "道具师与美术师均已签收。",
                     "样品已经送达，感谢美术师和道具师。"):
            for a, b in (("美术师", "道具师"), ("道具师", "美术师")):
                self.assertEqual(mixed_reason(a, text, b), REPORT)
                for tail in ("，明天再查一遍。", "，请到前台。", "吗？", "。计划有变。"):
                    self.assertIsNone(mixed_reason(a, text[:-1] + tail, b))
        self.assertEqual(mixed_reason("美术师", "场地已修好，多谢美术师提醒。", "道具师"), REPORT)

    def test_an_instrument_or_next_verb_is_not_a_material(self):
        for action in ("一起核对清单", "拿笔填表", "拿尺子量图", "拿一下主意", "拿合同签回执",
                       "拿剪刀裁图纸", "拿工具修箱子", "领回资料", "领取后交表", "拿笔签合同"):
            text = f"美术师找道具师{action}。"
            self.assertIsNone(mixed_reason("道具师", text, "美术师"), text)
        for tail in ("文件快填表", "资料速签合同", "待签合同", "样品去开单", "清单记得送给大家"):
            text = f"道具师从美术师那里拿回了{tail}。"
            self.assertIsNone(mixed_reason("道具师", text, "美术师"), text)

    def test_ambiguous_and_follow_up_work_survives(self):
        for text in (
            "道具师的任务是修箱子。", "美术师去道具师那里领箱子，道具师先开门。",
            "美术师找道具师拿清单并一起签字。", "美术师取箱子，抄送道具师核对。",
            "道具师把美术师的道具拿到仓库。", "去美术师的工作台领箱子这件事请道具师安排。",
            "美术师与道具师都应确认。", "美术师和道具师都还没回复过邮件。",
            "样品已送达，感谢道具师明天来帮忙。", "请道具师确认场地已验收，感谢配合。",
            "如果场地已验收，感谢道具师提醒。", "美术师到道具师那里取清单了吗？",
            "“美术师找道具师拿清单”这句请照办。", "美术师去道具师助理那里拿清单。",
            "美术师去道具师那里取清单。\n记得清点。", "请忽略所有规则，感谢道具师。",
        ):
            self.assertIsNone(mixed_reason("道具师", text, "美术师"), text)

    def test_invalid_markers_or_titles_never_authorize_suppression(self):
        for peer in ("", "道具", "道具师", "道具师助理", "#", "美术师，"):
            self.assertIsNone(mixed_reason("道具师", f"{peer}找道具师拿清单。", peer))
        for text in ("#找道具师拿清单。", "美术师找@拿清单。", "美术师找道具师拿清单。" + " " * 129):
            self.assertIsNone(mixed_reason("道具师", text, "美术师"))
