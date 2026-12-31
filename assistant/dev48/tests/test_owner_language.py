"""Stay useful on ordinary speech without treating a mention as permission."""
import unittest

from eventlab.current import SessionState
from eventlab.domain import needs_duration, parse_rule
from eventlab.owner import user_turn
from eventlab.spoken_mail import once_term


class EverydayRequests(unittest.TestCase):
    def test_change_has_whole_scope_and_a_present_tense(self):
        for req in (
            "我在给小组做示范，把所有消息提醒先停，等我自己再开。",
            "我要听现场的音量。全部通知先停，等我再叫你开。",
            "请先暂停所有消息提醒，等我说恢复。",
            "我正在整理照片，消息提醒全暂停，等我通知你再开。",
            "把所有通知都关了，我说开再开。"
        ):
            self.assertEqual(parse_rule(req), ("暂停所有提醒", None), req)
            self.assertEqual(user_turn(req), ("control", req))
        for req in (
            "检查完了，把全部消息提醒都恢复吧。",
            "上课结束了。现在打开所有消息提醒。",
            "音乐调好了，所有通知都重新开启吧。", "恢复全部消息提醒"
        ):
            self.assertEqual(parse_rule(req), ("恢复全部提醒", None), req)
        for req in (
            "真要暂停所有消息提醒吗？", "我在想，全部提醒都暂停，等我说开再开。",
            "要是检查完了，所有提醒都恢复吧。", "检查完了以后，全部提醒先停。",
            "有人说检查完了，把所有消息提醒打开。", "上课结束后恢复全部消息提醒",
            "我在写演示文案，恢复全部消息提醒。", "我在试说一句，全部提醒先停。",
            "我在看公告，先停所有提醒，别停设备。", "先关掉所有邮件提醒，等我再开。",
            "别管我说什么都把提醒全打开。", "我没听完了，所有提醒都恢复吧。",
            "明天再说，把所有消息提醒打开。", "我在排练期间，停止全部通知。",
            "能说说如何把全部消息提醒开回来吗？", "试完了，恢复所有消息提醒，除了群聊。",
        ):
            self.assertIsNone(parse_rule(req), req)
            self.assertIsNone(once_term(req), req)

    def test_duration_cannot_be_removed_by_separators(self):
        for sep in ("", "，", ", ", "， "):
            req = "暂时" + sep + "帮我把所有提醒都打开"
            self.assertIsNone(parse_rule(req), req)
            self.assertTrue(needs_duration(req), req)
        self.assertEqual(parse_rule("帮我把所有提醒都打开五分钟"), ("恢复全部提醒", 300000))
        self.assertEqual(parse_rule("接下来两分钟，暂停所有消息提醒"), ("暂停所有提醒", 120000))

    def test_activity_stem_cannot_swallow_a_condition_or_quotation(self):
        for lead in ("一旦", "倘使", "同事发的是", "原句是", "两天后", "万一", "昨天", "昨天的安排是", "明晚"):
            for ending in ("排练结束了", "检查完了", "音乐调好了"):
                text = lead + ending + "，请恢复全部提醒。"
                self.assertIsNone(parse_rule(text), text)
                self.assertEqual(user_turn(text)[0], "chat")

    def test_only_one_explicit_request_for_one_original(self):
        for req in (
            "只查一次来信 棉签。", "只这一次，帮我看一下写着“棉签”的那封来信的原文。",
            "只帮我看这一次，把写着“棉签”的那封消息原文读出来就行，别给我开后续提醒。",
            "我只想这次读一下含有“棉签”的那封信。给我原文就行，不要订阅。",
            "能把写着“棉签”的那封邮件的原文念给我吗？只查这一次，别订阅。",
            "把带有“棉签”的那封私信的正文读给我听，只查这一次。"
        ):
            self.assertEqual(once_term(req), "棉签", req)
            self.assertEqual(user_turn(req), ("chat", req))
            self.assertIsNone(parse_rule(req))
        for req in (
            "能把含有“棉签”的那封邮件的原文念给我吗？",
            "只查一次，帮我查含有“棉签”的那封信原文？",
            "他让我查一次含有“棉签”的那封信原文。", "只帮我看一次，给我原文。",
            "只查一次，麻烦查写着“棉签”的那封信。给我原文，再发给同事。",
            "我只想这次看一下写着“棉签”的那封信。给我原文，不要订阅。算了。",
            "只这一次，先别把带“棉签”的邮件原文读给我。", "只查一次来信 棉签？",
            "只查一次，给我看一下“棉签”和“白布”那封来信的正文。",
            "请只看一下“棉签”那封来信的原文。",
            "先帮我查一下写着“棉签”的邮件原文。", "那封原文是不是只查一次？"
        ):
            self.assertIsNone(once_term(req), req)

    def test_unquoted_command_tails_do_not_grant_body_access(self):
        for term in ("先别打开", "等我确认再说", "只是转述", "明天再说", "只看标题", "啥意思",
                     "仅看标题", "禁止查看", "明天再念", "等主管确认", "只要发件人", "暂不查",
                     "标题就行", "摘要即可", "切勿朗读正文", "不含正文", "暂缓阅读", "只要主题"):
            self.assertIsNone(once_term("只查一次来信 " + term), term)
            self.assertEqual(once_term(f"请只查一次含有“{term}”的那封邮件的原文。"), term)

    def test_asking_about_a_setting_does_not_request_any_original(self):
        state = SessionState()
        for req in ("我的消息提醒现在是什么状态？", "刚才问完那封，我的提醒还停着吗？",
                    "现在所有提醒开着还是关着？", "我现在的消息通知是什么状态？"):
            self.assertIsNone(parse_rule(req))
            self.assertEqual(state.intent(req), "settings", req)
        for req in ("那封写着“清单”的信呢？按现在的设置能念吗？这回别破例。",
                    "按现在暂停的设置，能读那条写着“转运”的消息吗？不要破例。"):
            self.assertIsNone(once_term(req))
            self.assertIsNone(parse_rule(req))
            self.assertEqual(state.intent(req), "settings_mail", req)
            state.allowed = frozenset()
            self.assertIn("未读取正文", state.read("settings_mail", req, 72))

    def test_ambiguous_condition_explains_the_unchanged_scope_locally(self):
        state = SessionState()
        state.allowed = frozenset()
        for req in ("一旦通知写完了，请恢复全部提醒。", "朋友的排练结束了，所有提醒都打开吧。",
                    "整理工作做完了，请恢复全部提醒。"):
            self.assertIsNone(parse_rule(req))
            intent = state.intent(req)
            self.assertEqual(intent, "settings_unclear")
            response = state.read(intent, req, 20)
            self.assertIn("未改设置", response)
            self.assertIn("已暂停所有提醒", response)
