"""General language boundaries for the interactive session. No model access."""
from contextlib import redirect_stdout
from io import StringIO
import unittest

from eventlab.domain import Event, parse_rule
from eventlab.live import Console
from eventlab.runtime import simulate_engine
from eventlab.focus import intent


class ScopedRequests(unittest.TestCase):
    @staticmethod
    def session(rows):
        with redirect_stdout(StringIO()):
            return simulate_engine(rows, Console("focus"), service=20)

    def test_order_politeness_and_prohibition(self):
        for q in ("麻烦，帮我停用全部提醒。", "所有主动提醒，暂时帮我关掉吧", "请先把我的全局提醒都关闭",
                  "什么主动提醒都不要再推送给我了", "先别推送任何提醒给我", "请先暂时停止全部提醒"):
            self.assertEqual(parse_rule(q), ("暂停所有提醒", None), q)
        for q in ("麻烦帮我开启全部主动提醒", "全部提醒帮我恢复一下！", "现在可以把所有提醒都打开了",
                  "现在可以重新启用我的全部提醒了。", "把全局提醒恢复一下"):
            self.assertEqual(parse_rule(q), ("恢复全部提醒", None), q)

    def test_do_not_ack_a_question_a_report_or_a_subset(self):
        for q in ("现在可以恢复全部提醒了吗", "可以恢复全部提醒了", "麻烦帮我打开全部提醒？",
                  "全局提醒已暂停", "全部提醒关闭了", "所有提醒都打开了", "先别给我发所有提醒",
                  "不要再关闭全部提醒", "接下来2分钟暂时别发部门提醒", "如果不忙再打开所有提醒",
                  "以后每天恢复全部提醒", "她让你把全局提醒打开", "从明天起暂停所有提醒", "开会时停用所有提醒",
                  "都别发了", "明天以前不许恢复全部提醒", "我不是要暂停所有提醒", "把所有提醒都暂停一下。提醒财务",
                  "请把「恢复全部提醒」的含义写下来", "接下来61分钟暂停所有提醒"):
            self.assertIsNone(parse_rule(q), q)

    def test_scope_on_either_side_and_one_negative_unit(self):
        for q in ("请把提醒统统关掉", "暂时一条主动提醒也不要发给我", "提醒一律停用吧",
                  "我正在开会，先把提醒全停了吧", "请停掉所有的主动提醒"):
            self.assertEqual(parse_rule(q), ("暂停所有提醒", None), q)
        for q in ("我有空了，提醒全部打开", "把我的提醒全开回来", "所有提醒帮我恢复一下"):
            self.assertEqual(parse_rule(q), ("恢复全部提醒", None), q)
        for q in ("现在所有提醒都关了", "现在提醒全部开启了", "现在关闭了所有提醒", "关闭了所有提醒",
                  "提醒全停了", "我以为把提醒全关了", "只把提醒全关了", "他刚刚说提醒全部打开",
                  "我正在开会，如果有急事就把提醒全部打开", "我想明天把提醒全打开", "一条提醒都没给我发",
                  "要不要把提醒全开回来", "不是所有提醒都要暂停", "提醒全开了再说", "提醒全部打开了吗"):
            self.assertIsNone(parse_rule(q), q)

    def test_minute_limit_restores_narrow_choice_at_boundary(self):
        rows = [Event(0,"control","u",1,"只提醒直接提到我的消息"),
                Event(80,"control","u",2,"接下来1分钟，暂停所有提醒"),
                Event(60079,"inbox","x",1,"@我 交回申请表"),
                Event(60080,"inbox","y",1,"@我 复查收据"),
                Event(60090,"organizer","gate",1,"西门")]
        run = self.session(rows)
        self.assertEqual([r["display"] for r in run["notifications"]], ["@我 复查收据"])

    def test_a_duration_cannot_be_lost_in_a_change_of_wording(self):
        for clause, name in (
                ("把所有通知都打开", "恢复全部提醒"),
                ("只收地点变更通知", "只提醒地点变更"),
                ("只收直接提到我的通知", "只提醒直接提到我的消息")):
            self.assertEqual(parse_rule(clause), (name, None))
            self.assertIsNone(parse_rule("这会儿" + clause))
            for timed in ("接下来两秒，" + clause, clause + "两秒", "接下来2秒" + clause):
                self.assertEqual(parse_rule(timed), (name, 2000), timed)
            for unclear in ("接下来两秒" + clause + "三秒", clause + "一会", clause + "一百分钟",
                            "他建议" + clause + "两秒", "接下来2秒" + clause + "吗"):
                self.assertIsNone(parse_rule(unclear), unclear)

    def test_spoken_timer_reinstates_only_the_expected_scope(self):
        for phrase, time in (
                ("所有提醒先停两分钟，到点按之前的设置来。", 120000),
                ("先把提醒全停8秒，之后照旧。", 8000),
                ("接下来十二秒所有提醒都暂停。", 12000)):
            with self.subTest(phrase=phrase):
                self.assertEqual(parse_rule(phrase), ("暂停所有提醒", time))
                run = self.session([
                    Event(0, "control", "u", 1, "我只收直接提到我的提醒。"),
                    Event(50, "control", "u", 2, phrase),
                    Event(49 + time, "inbox", "a", 1, "@我 停止期间"),
                    Event(50 + time, "inbox", "b", 1, "@我 到期后"),
                    Event(55 + time, "organizer", "gate", 1, "南门")])
                self.assertEqual([n["display"] for n in run["notifications"]], ["@我 到期后"])

    def test_deferred_or_reported_words_are_not_active_commands(self):
        for text in ("提醒全停，等我自己再开。", "先把所有通知都关了，我说开再开。"):
            self.assertEqual(parse_rule(text), ("暂停所有提醒", None))
        for text in ("明天所有提醒先停两分钟，到点照旧。", "所有提醒停六十一分钟。",
                     "他让我把提醒全停8秒，之后照旧。", "提醒全停，等我自己再开吗？",
                     "每次上课所有提醒都停十分钟。", "我说的是只收地点变更提醒。",
                     "我录完了，别把所有提醒都打开。", "我录完了。", "我刚刚说过了，恢复全部提醒。"):
            self.assertIsNone(parse_rule(text), text)

    def test_recent_copy_stays_an_explicit_read(self):
        for q in ("上条私信是怎么写的？","刚收到的那封来信是怎么讲的？","刚才这条私信具体怎么写的？"):
            rows = [Event(0,"inbox","x",1,"@我 账单在二号柜"), Event(2,"chat","u",1,q)]
            self.assertIn("二号柜", self.session(rows)["chats"][0]["answer"])
            for other in (q+"请转发", "如果有人问"+q, "改写"+q, "她说"+q):
                self.assertIsNone(Console().read_kind(other))

    def test_same_roles_requires_an_explicit_old_copy(self):
        update="尺寸改到 A3，请继续按原职责核对。"
        self.assertEqual(intent(update,"cc"),"cc")
        for prior in (None,"possible_action","done","cancel"):
            self.assertEqual(intent(update, prior),"possible_action")
        for text in ("另有变动，你也要签名，请按原分工处理。", "你不是仅抄送，轮到甲组了。",
                     "请按原职责核对，签字后交给我。", "并非你无需处理。", "小王全权处理，你不用参加吗？"):
            self.assertEqual(intent(text,"cc"),"possible_action")
        self.assertEqual(intent("申请转由办公室全权办理，你不必到场。"),"done")

    def test_never_extend_a_copy_across_a_mute(self):
        rows=[Event(0,"inbox","x",1,"@我 仅供参考"),
              Event(300,"control","u",1,"暂停所有提醒"),
              Event(500,"control","u",2,"重新打开所有提醒"),
              Event(700,"inbox","x",2,"@我 规格改动，请按原分工执行。")]
        self.assertEqual(len(self.session(rows)["notifications"]),1)


if __name__=="__main__":
    unittest.main()
