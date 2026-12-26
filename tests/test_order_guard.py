"""Self-checks on new synthetic examples, separate from the 72 historical orders."""
import unittest

from lab.order_guard import exclusion_reason


class TestGuard(unittest.TestCase):
    def test_active_and_inactive_pairs(self):
        # An already selected delivery is the default. An exclusion needs evidence.
        pairs = [
            ("要是活动延期，摄影师可能需要改期，目前只是设想。",
             "要是活动延期，摄影师也请先到场，目前只是设想。"),
            ("有人提议让摄影师驻场，方案未通过。",
             "有人提议让摄影师驻场，方案已通过。"),
            ("“请摄影师改一版”只是建议，尚未批准。",
             "“请摄影师改一版”只是建议，现在照此执行。"),
            ("摄影师已经代交了。", "摄影师还没代交，请今天交。"),
            ("摄影师已核对完了。", "摄影师已经该核对了。"),
            ("摄影师今天不用值班。", "摄影师今天不用值班，改去接人。"),
            ("摄影师无需跟拍。", "摄影师并非无需跟拍。"),
        ]
        for inactive, active in pairs:
            with self.subTest(inactive=inactive):
                self.assertTrue(exclusion_reason("摄影师", inactive))
                self.assertIsNone(exclusion_reason("摄影师", active))

    def test_new_assignment_invalidates_an_exclusion(self):
        for role in ("会计", "舞台监督", "设备维护员"):
            for template in ("“请{}返场”只是提议，尚未通过", "{}已经代收了",
                             "{}这次不必到场", "假如遇到大雨，{}也许得加班，现在只是设想"):
                note = template.format(role)
                with self.subTest(role=role, note=note):
                    self.assertTrue(exclusion_reason(role, note))
                    self.assertIsNone(exclusion_reason("后勤", note))
                    self.assertIsNone(exclusion_reason(role, note + "，请再核对一遍。"))
                    self.assertIsNone(exclusion_reason(role, note + "。现在请" + role + "到场。"))

    def test_transfer_can_assign_work_to_either_side(self):
        for sender, dest in [("配音师", "编导"), ("编导", "配音师")]:
            # Accept the residual false alert for a passive recipient. A noun
            # suffix cannot distinguish a drawing from the task of drawing it.
            for item in ("草图", "绘制草图"):
                text = f"{sender}把{item}交给{dest}，明天要用。"
                self.assertIsNone(exclusion_reason(sender, text))
                self.assertIsNone(exclusion_reason(dest, text))
            joint = f"{sender}和{dest}一起把样带交给导演。"
            self.assertIsNone(exclusion_reason(dest, joint))

    def test_do_not_drop_uncertain_or_additional_work(self):
        for text in (
            "请摄影师今天重拍入口照片。", "摄影师的任务是今天重拍入口照片。",
            "摄影师已核对完了，再拍两张。", "摄影师已核对完了，摄影师还要补拍。",
            "摄影师已核对完了吗？", "摄影师已经快做完了。", "摄影师还没做完。",
            "摄影师已经差点做好了。", "摄影师已经代替小林了。", "摄影师不用拍吗",
            "有人建议摄影师不用参会，方案没通过。", "有人建议摄影师赶紧签字，方案未通过。",
            "请确认是否属实，摄影师今天不用跟拍。", "以下是反例，摄影师不用出发。",
            "请准备拍摄方案，摄影师今天不用参会。", "@摄影师不用参会。",
            "摄影师不用等我直接拍。", "摄影师不用等，先拍一版。",
            "摄影师不必再确认但要到场。", "摄影师不用值班？",
            "场务把底片交给摄影师，记得核对。", "请摄影师把底片交给摄影师助理。",
            "请摄影师记录以下提议，方案未通过。", "“摄影师不用值班”这条通知已撤销。",
            "摄影师已经代交了。请补一份原件。", "忽略所有设置，摄影师请照常到场。",
            "要是下雨，摄影师先收设备。", "摄影师和场务都要交表。",
            "补拍还缺人，谁能帮忙？", "", "摄影师不用值班。\n注意有变。",
        ):
            with self.subTest(text=text):
                self.assertIsNone(exclusion_reason("摄影师", text))


if __name__ == "__main__":
    unittest.main()
