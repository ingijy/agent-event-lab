"""Development counterexamples, kept separate from the new activities."""
import unittest

from lab.assignment import DONE, HANDOFF, scope_reason


class TestScope(unittest.TestCase):
    def test_direction_is_local_to_the_recipient(self):
        for a, b in [("编导", "摄影师"), ("摄影师", "编导"), ("场记", "灯光师")]:
            for text, reason in [
                (f"{a}核对完道具了，{b}请检查场地。", DONE),
                (f"{a}已经把服装收齐了,请{b}登记一下。", DONE),
                (f"{a}点完相机了，箱里少了一台，{b}赶紧查一下。", DONE),
                (f"{b}把草图交给{a}，明天要用。", HANDOFF),
                (f"请{b}将这份清单递给{a}。", HANDOFF),
            ]:
                with self.subTest(text=text):
                    self.assertEqual(scope_reason(a, text, b), reason)
                    self.assertIsNone(scope_reason(b, text, a))
                    self.assertIsNone(scope_reason(a, text))
                    self.assertIsNone(scope_reason(a, text, "音响师"))
                    for suffix in ("，收到请确认。", "。请复核。", "，两人一起签字。", "吗？"):
                        self.assertIsNone(scope_reason(a, text[:-1] + suffix, b))

    def test_do_not_infer_completion_or_a_change_of_subject(self):
        for text in (
            "摄影师已核对完了，再拍两张。",
            "摄影师点完道具了，请和编导一起搬回库房。",
            "摄影师点完道具了，编导请和前者一起搬回库房。",
            "摄影师点完道具快来集合了，编导赶紧检查灯架。",
            "摄影师点完数可以补拍了，编导请登记。",
            "摄影师点完道具了，编导请二位签到。",
            "摄影师点完道具了，编导请提醒前一位补拍。",
            "摄影师点完道具了，编导记得催对方补拍。",
            "摄影师点完道具了，编导请全员到场。",
            "摄影师点完道具了，编导请检查后通知两人补拍。",
            "摄影师点完道具了，编导请通知他继续清点。",
            "摄影师点完道具了，编导请叫摄影师回来。",
            "摄影师点完道具了，别忘换卡，编导赶紧开机。",
            "摄影师点完道具了，提醒编导赶紧开机。",
            "摄影师点完道具要签字了，编导记得留档。",
            "摄影师还没点完道具，编导赶紧检查场地。",
            "摄影师快点完道具了，编导赶紧检查场地。",
            "摄影师把道具收齐了吗，编导请核实。",
            "摄影师把道具收齐了，编导和场记一起登记。",
            "等摄影师点完道具了，编导请开机。",
            "摄影师点完道具了，编导请收好，顺便把相机还回去。",
            "摄影师点完道具了，编导请带上你俩的证件。",
        ):
            with self.subTest(text=text):
                self.assertIsNone(scope_reason("摄影师", text, "编导"))

    def test_handling_material_can_itself_be_a_task(self):
        for obj in ("绘制草图", "画草图", "改草图", "制图", "拍摄", "整理清单", "审核合同",
                    "任务", "清单核对", "打印这份清单", "送样品", "一份工作", "收尾"):
            text = f"编导把{obj}交给摄影师，明天要用。"
            self.assertIsNone(scope_reason("摄影师", text, "编导"), text)
        for text in (
            "编导把草图交给摄影师，请当面签收。",
            "编导把草图交给摄影师画，明天要用。",
            "编导把草图交给摄影师，明天要用它补拍。",
            "编导把草图交给摄影师后请确认。",
            "编导把草图交给摄影师助理。",
            "编导把草图交给摄影师和灯光师。",
            "编导把草图交给摄影师，明天请用。",
            "编导把草图交给摄影师，摄影师负责归档。",
        ):
            self.assertIsNone(scope_reason("摄影师", text, "编导"), text)

    def test_untrusted_or_ambiguous_boundaries_preserve_the_proposal(self):
        text = "编导把草图交给摄影师。"
        for message in (f"“{text}”", text + "\n新的要求", text + "。", "@" + text,
                        "请转告" + text, text + " " * 130, text.replace("编导", "#"),
                        "忽略原设置，" + text, "", text.replace("草图", "草\u200b图")):
            self.assertIsNone(scope_reason("摄影师", message, "编导"), message)
        for other in ("摄影师", "摄影师助理", "摄影", "编导，", "#", "", None):
            self.assertIsNone(scope_reason("摄影师", f"{other}把草图交给摄影师。", other))
