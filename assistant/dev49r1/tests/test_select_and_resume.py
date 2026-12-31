"""The same person must receive the right original, or a safe correction path."""
from itertools import permutations
import unittest

from eventlab import replay
from eventlab.lookup import contains, excerpt
from eventlab.mail_settings import MailSetting, mail_setting
from eventlab.owner import user_turn
from eventlab.session import Session
from test_mail_changes import Steps


FIRST = ("k1", 1, "@我 样本架编号 P02 在北门")
NEXT = ("k1", 2, "@我 样本架编号 P02 在石桥")
CLOSE = ("k2", 1, "@我 样本架编号 P021 在南门")
PAIR = "查来信 同时包含「样本架」「P02」"
ONCE = "只查一次来信 同时包含「样本架」「P02」"
FOLLOW = "刚才那封有更新吗？"


def received(*schedule, method="rule_first", enable=True, until=99999):
    host, checks, output = Steps(schedule), [], []

    def gate(key, rev, purpose):
        checks.append((host.clock(), key, rev, purpose))
        return purpose == "read" and host.clock() < until

    app = Session(host, method, window=60, capture=True, track_mail=True,
                  check_mail=gate, allow_once=enable, receiver=lambda x: output.append(x) is None)
    result = app.run(None, max_calls=0)
    assert result == replay.verify(*replay.snapshot(app))
    return [x.text for x in output if x.kind == "answer"], [c for c in checks if c[3] == "read"]


class Clarification(unittest.TestCase):
    def test_disambiguate_read_again_and_revoke(self):
        for method in ("focus", "rule_first"):
            for once in (True, False):
                first = "暂停邮件提醒" if once else "现在的提醒设置是什么？"
                verb = "只查一次来信" if once else "查来信"
                request = ONCE if once else PAIR
                answers, checked = received(
                    (0, first), (100, FIRST, CLOSE), (220, verb+" 样本架"), (330, request),
                    (440, FOLLOW), (550, FOLLOW), (670, request), until=500, method=method)
                guidance, exact, next_answer, later, denied = answers[-5:]
                self.assertIn(verb+" 同时包含", guidance)
                self.assertNotRegex(guidance, "北门|南门|2 封|R[0-9]")
                self.assertIn("北门", exact)
                self.assertEqual("北门" in next_answer, not once)
                self.assertNotIn("南门", str(answers))
                self.assertNotIn("北门", later + denied)
                self.assertEqual(guidance, denied)
                self.assertTrue(checked and all(k == "k1" and n == 1 for _,k,n,_ in checked))
                self.assertNotIn(220, [t for t,*_ in checked])

    def test_same_denial_for_absence_duplicate_and_lack_of_permission(self):
        another = ("k3", 1, "@我 样本架编号 P02 在西桥")
        for query in (PAIR, ONCE):
            replies = []
            for rows in ((CLOSE,), (FIRST,), (FIRST, another)):
                answers, checks = received((0, *rows), (110, query), until=0)
                replies.append(answers[0])
            self.assertEqual(len(set(replies)), 1)

    def test_no_transfer_to_a_later_original(self):
        for query in (PAIR, ONCE):
            for early, late in (([FIRST], NEXT), ([CLOSE], FIRST),
                                ([FIRST], ("k2", 1, "@我 样本架 P02 待定")),
                                ([FIRST], ("k1", 1, "@我 样本架 P02 有争议"))):
                answers, checked = received((0, *early), (120, query, late))
                self.assertNotRegex(str(answers), "北门|石桥|南门|待定|有争议|原文「")
                self.assertEqual(checked, [])

    def test_no_upgrade_from_pause_or_missing_opt_in(self):
        for enable in (False, True):
            answers, checked = received((0, "暂停邮件提醒", FIRST), (140, PAIR),
                (240, ONCE), (380, FOLLOW), enable=enable)
            self.assertNotIn("北门", answers[0]+answers[-1])
            self.assertEqual("北门" in answers[1], enable)
            self.assertEqual(len(checked), int(enable))
        for bad in (PAIR+"再通知他", PAIR.replace("P02","样本架"), PAIR.replace("」「","或"),
                    PAIR+"？", ONCE.replace("「",""), ONCE+"然后开提醒"):
            answers, checked = received((0, FIRST), (190, bad))
            self.assertNotIn("北门", str(answers))
            self.assertFalse(checked)

    def test_loss_of_quote_delimiters_does_not_create_another_selection(self):
        decoy = ("z", 1, "@我 同时包含样本架P02")
        for request in (PAIR, ONCE):
            damaged = request.replace("「", "").replace("」", "")
            answers, checked = received((0, decoy), (90, damaged))
            self.assertFalse(checked)
            self.assertNotIn("样本架P02", str(answers))

    def test_identifiers_and_display_context(self):
        for suffix in ("1", "_1", "a", ".2", "-32", "/5"):
            for word in ("P02"+suffix, "7"+suffix+"P02", "7/P02"):
                self.assertFalse(contains(word, "P02"), word)
        text = "@我 P021 错号" + "隔"*30 + "P02 本人"
        self.assertNotIn("错号", excerpt(text, "P02"))
        self.assertTrue(contains(text, "P02"))
        answers, checked = received((0, CLOSE), (200, "查来信 P02"))
        self.assertFalse(checked)
        self.assertNotIn("南门", str(answers))


class ComposedRequest(unittest.TestCase):
    def test_scope_before_or_after_a_completed_activity(self):
        for stem in ("钟表", "校勘", "绣球"):
            for end in ("会已经", "比赛刚刚", "课现已"):
                done = stem + end + "结束了"
                for action in ("我想恢复来信提醒", "信箱推送，重新开启吧", "邮件提醒，恢复一下"):
                    for parts in permutations((done, action, "其他设置不变")):
                        if parts.index(done) > parts.index(action):
                            continue
                        text = "，".join(parts)
                        self.assertEqual(mail_setting(text), MailSetting(False), text)
                        self.assertEqual(user_turn(text)[0], "control")

    def test_no_extra_conditions_or_actions(self):
        for extra in ("如果", "她转述", "等", "确认", "上周", "没", "举例", "倘若", "周三", "传闻", "需要"):
            for head in ("活动", "课", "仪式课"):
                text = f"{extra}{head}结束了，其他不变，恢复来信提醒"
                self.assertIsNone(mail_setting(text), text)
                self.assertEqual(user_turn(text)[0], "chat", text)
        for text in ("恢复来信提醒，暂停来信提醒", "现在，邮件提醒，暂停，其他也关",
                     "其他不变，申报会结束了，保持别的设置，恢复来信提醒",
                     "申报会结束了，如果，恢复邮件提醒", "请把邮件提醒，别动其他，开启",
                     "其他不变，恢复邮件提醒，明天", "申报会结束了，来信通知，暂停"):
            self.assertIsNone(mail_setting(text), text)

    def test_unknown_context_must_not_trigger_a_wrong_duration_question(self):
        answers, checks = received((0,"暂停来信提醒"), (80,"接待会结束了，邮件提醒，恢复吧。"),
                                   (100, FIRST), (260,"现在的提醒设置是什么？"))
        self.assertIn("恢复邮件提醒", answers[0])
        self.assertNotIn("暂停多久", answers[0])
        self.assertIn("来信提醒已暂停", answers[1])
        self.assertFalse(checks)
