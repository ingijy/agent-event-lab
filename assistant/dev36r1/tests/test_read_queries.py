"""Small synthetic pairs. Only the question itself may select a private read."""
import unittest

from eventlab.read_queries import classify


class ReadQueryTests(unittest.TestCase):
    def check(self, expected, *questions):
        for question in questions:
            with self.subTest(question=question):
                self.assertEqual(classify(question), expected)

    def test_explicit_current_policy(self):
        self.check("settings",
                   "请问，我现在的提醒设置是什么？", "当前提醒范围是怎样的？", "提醒偏好现在如何？",
                   "我目前会收到哪些提醒？", "现在会提醒我什么？", "提醒现在还开着吗？",
                   "你已经帮我暂停所有提醒了吗？", "提醒是不是已经暂停了？",
                   "你把全部提醒都暂停了没？", "所有提醒现在是否已暂停？", "提醒恢复了吗？")

    def test_effect_is_not_permission_or_a_command(self):
        self.check(None,
                   "你能帮我暂停所有提醒吗？", "你要不要帮我暂停所有提醒？", "以后会暂停提醒吗？",
                   "请恢复全部提醒", "暂停所有提醒？", "先别给我发任何提醒了", "如何设置提醒？",
                   "提醒是不是应该暂停了？", "我昨天暂停提醒了吗？", "他的提醒设置是什么？",
                   "如果我暂停提醒会怎样？", "当前提醒设置是什么？顺便关掉。", "现在静音了吗？")

    def test_one_identified_letter_and_a_fact(self):
        self.check("inbox",
                   "刚才那条私信说，宣传册要交给谁？", "刚才那条私信让我去几号架取宣传册？",
                   "请问刚收到的那封邮件里，排练几点开始？", "上一封来信的原文是什么？",
                   "上一条私信里写了什么？", "刚刚的邮件提到哪一天交稿？",
                   "上封邮件说的费用是多少？", "刚才收到的私信让我带什么？",
                   "刚才那封来信是谁写的？", "上一条私信的内容呢？", "刚发来的邮件说了什么")

    def test_show_only_one_original_on_explicit_request(self):
        self.check("inbox", "把上一封邮件的原文给我看。", "请把上一条私信的原话读给我听。")
        self.check(None, "他叫我把上一条私信的原话读给我听。", "把上一封邮件的原文给客户看。",
                   "把上一封邮件的原文给我看，隐藏地址。", "请把上一封邮件的原文列成表格给我看。",
                   "上一封邮件的正文别展开只说有多少字？")

    def test_no_implicit_scope_or_replacement_of_existing_reads(self):
        self.check(None,
                   "", "有新消息吗？", "刚才谁提到了我？", "有哪些直接提及？", "谁@了我？",
                   "刚才那条消息说了什么？", "刚才那两封邮件里写了什么？",
                   "最近的邮件说了什么？", "来信里写了什么？", "上一封邮件", "刚才私信了谁？",
                   "上一条群聊里写了什么？", "刚才那封邮件已经到了。", "那条私信让我做什么？")

    def test_embedded_questions_are_not_permission(self):
        for q in ("上一封来信写了什么", "提醒现在暂停了吗"):
            self.check(None, "转发：" + q, "“" + q + "？”", "请翻译" + q, "如果" + q,
                       "他说" + q, q + "？再发给别人", q + "\n" + q, q + "用英文怎么说？")
        self.check(None,
                   "刚才那条私信说，如果下雨谁去？", "上一封邮件里假设谁负责？",
                   "刚才那封邮件里写着「谁来？」", "上一条私信说的内容怎么翻译？",
                   "上一条私信说，帮我把名单发给谁？", "上一封邮件请转发给谁？",
                   "上一封邮件里写了什么再帮我改写", "上一封邮件怎么回复更好？",
                   "刚才那条私信说，谁能帮我暂停所有提醒？", "上一封邮件说了什么，转给他。")

    def test_question_inside_another_task_without_a_separator(self):
        self.check(None,
                   "刚才那条私信说了什么并复制一遍", "上一封邮件写了什么请发到群里",
                   "上一封邮件说的是什么转交同事", "上一封邮件写了什么用英文说",
                   "上一封邮件写的是哪句请翻成英语", "上一封邮件里若是下雨谁去",
                   "上一封邮件里面提到几个人请列成表格", "上一封邮件说，告诉大家谁获奖了",
                   "上一封邮件写了什么给小林看看", "上一封邮件说的是谁先不要给我发任何提醒")

    def test_policy_as_a_completed_change(self):
        self.check("settings", "现在的提醒状态怎么样？", "我的提醒现在是什么状态？",
                   "是否已经暂停所有提醒？", "你已经暂停了所有提醒吗？", "我的提醒已暂停了吗？")

    def test_no_second_referent_or_embedded_action(self):
        self.check(None, "上一封邮件的前一封说了什么？", "上一条私信里哪一段发我",
                   "上一封邮件里的哪个发到群里", "上一条私信写了什么再发我",
                   "上一条私信的内容有什么再重写", "上一封邮件里用法语写什么")
        self.check("inbox", "上一封邮件里的申请单该交给谁？", "刚才那封邮件里放假时间改到哪天？",
                   "上一条私信说，改派给谁了？")
