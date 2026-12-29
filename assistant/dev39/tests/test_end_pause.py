"""An early end to a timed mute, observed at the foreground receiver."""
import unittest

from eventlab.session import LiveInbox, OwnerInput, Reply, Session, Source


END = ("解除临时暂停", "提前结束临时暂停")
MUTE = "接下来1秒暂停所有提醒"
OPEN = "接下来2秒恢复全部提醒"
MAIL = "只提醒直接提到我的消息"
PLACE = "只提醒地点变更"
OLD = ("inbox", "old", 1, "@我 请核对蓝色票据")
NEW = ("inbox", "new", 1, "@我 请领取钥匙")
LATER = ("inbox", "later", 1, "@我 请归还雨伞")
EAST = ("organizer", "gate", 1, "东门")
WEST = ("organizer", "gate", 2, "西门")


class TimedInbox(LiveInbox):
    """Feed one timestamp at a time, including commands tied with new mail."""
    def __init__(self, steps):
        super().__init__()
        self.owner = OwnerInput(self)
        self.now = self.seq = 0
        self.steps = list(steps)

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if active:
            for future in active:
                future.result(timeout=3)
        elif self.steps and (deadline is None or self.steps[0][0] <= deadline):
            self.now, *items = self.steps.pop(0)
            for item in items:
                if isinstance(item, str):
                    self.seq += 1
                    self.owner.post(self.seq, item)
                else:
                    Source(self, item[0]).post(*item[1:])
            if not self.steps:
                self.close()
        elif deadline is not None:
            if deadline <= self.now:
                raise AssertionError("No clock progress")
            self.now = deadline


class EndPauseTests(unittest.TestCase):
    def play(self, *steps, method="rule_first", once=False):
        notes = []
        app = Session(TimedInbox(steps), method, window=40, allow_once=once,
                      receiver=lambda note: notes.append(note) is None)

        def reply(job):
            self.assertEqual(job.kind, "chat")
            return Reply("离线答复", finish_reason="stop")

        stats = app.run(reply, max_calls=1)
        self.assertEqual(stats["received"], sum(len(step) - 1 for step in steps))
        self.pushes = [n.text for n in notes if n.kind == "push"]
        self.answers = {n.at: n.text for n in notes if n.kind == "answer"}
        return notes

    def test_end_restores_latest_permanent_scope_without_backfill(self):
        for method in ("rule_first", "focus"):
            for end in END:
                with self.subTest(method=method, end=end):
                    self.play((0, PLACE, MAIL, "/查"), (20, OPEN), (40, MUTE),
                              (60, OLD), (80, end, NEW), (150, EAST), (200, "/查"),
                              (1100, WEST), (1200, LATER), (2100, "/查"), method=method)
                    self.assertEqual(self.pushes, [NEW[-1], LATER[-1]])
                    self.assertEqual(self.answers[200], self.answers[0])
                    self.assertEqual(self.answers[2100], self.answers[0])

    def test_previous_scope_after_another_overlay_does_not_guess(self):
        for method in ("rule_first", "focus"):
            with self.subTest(method=method):
                notes = self.play((0, MAIL), (10, "接下来5秒只提醒地点变更"), (20, MUTE),
                                  (30, "恢复暂停前的提醒设置"), (40, EAST), (100, OLD),
                                  (200, "/查"), (300, "解除临时暂停"),
                                  (400, NEW), (460, WEST), (550, "/查"), method=method)
                warning, = [n for n in notes if n.kind == "control" and n.at == 30]
                for word in ("未改设置", PLACE, MAIL, "解除临时暂停"):
                    self.assertIn(word, warning.text)
                self.assertEqual(self.pushes, [NEW[-1]])
                self.assertIn("已暂停", self.answers[200])
                self.assertIn(MAIL, self.answers[550])

    def test_previous_scope_only_affects_this_mute(self):
        self.play((0, MAIL), (10, OPEN), (20, MUTE), (50, "恢复原来的提醒范围"),
                  (100, OLD), (1050, MUTE), (1100, "恢复暂停前的提醒设置"),
                  (1200, NEW), (1300, WEST), (1400, "/查"))
        self.assertEqual(self.pushes, [NEW[-1]])
        self.assertIn(MAIL, self.answers[1400])

    def test_one_time_read_and_prior_range_are_separate(self):
        notes = self.play((0, PLACE, MUTE, OLD), (10, "只查一次来信 票据"),
                          (20, "查来信 票据"), (40, "我开完会了，恢复之前的提醒设置吧"),
                          (80, "刚才那封有更新吗？"), (160, NEW), (250, WEST), once=True)
        self.assertEqual(sum(OLD[-1] in n.text for n in notes), 1)
        self.assertIn(OLD[-1], self.answers[10])
        self.assertEqual(len(self.pushes), 1)
        self.assertIn("西门", self.pushes[0])

    def test_default_and_explicit_open_both_deliver_both_categories(self):
        for start, end in (((0, MUTE), END[0]), ((0, MAIL, MUTE), "/开")):
            with self.subTest(end=end):
                self.play(start, (900, OLD), (999, end, EAST, NEW), (1100, WEST))
                self.assertEqual(len(self.pushes), 3)
                for text in ("东门", NEW[-1], "西门"):
                    self.assertTrue(any(text in p for p in self.pushes), self.pushes)

    def test_no_live_timed_mute_leaves_scope_and_expiry_alone(self):
        for start, at in (((0, "/停"), 100), ((0, MAIL), 100),
                          ((0, MAIL, MUTE), 1000), ((0, "/停", OPEN), 100)):
            for end in END:
                with self.subTest(start=start, at=at, end=end):
                    tail = ((at + 50, EAST), (at + 100, "/查"), (2100, LATER, "/查"))
                    self.play(start, (at, NEW), *tail)
                    baseline = self.pushes, self.answers[at + 100], self.answers[2100]
                    self.play(start, (at, end, NEW), *tail)
                    self.assertEqual((self.pushes, self.answers[at + 100], self.answers[2100]),
                                     baseline)

    def test_owner_quotes_and_external_mail_cannot_end_the_pause(self):
        for item in ("恢复", "照常", "“解除临时暂停”", "同事说提前结束临时暂停",
                     "解除临时暂停？", ("inbox", "quote", 1, END[0])):
            with self.subTest(item=item):
                self.play((0, MUTE), (100, item), (200, NEW), (1000, LATER))
                self.assertEqual(self.pushes, [LATER[-1]])

    def test_completed_one_time_read_does_not_expand_the_restored_scope(self):
        notes = self.play((0, PLACE, MUTE, OLD), (10, "只查一次来信 票据"),
                          (100, END[1]), (150, "查来信 票据"), (200, "刚才那封有更新吗？"),
                          (250, NEW), (300, EAST), once=True)
        self.assertIn(OLD[-1], self.answers[10])
        self.assertTrue({150, 200}.issubset(self.answers))
        self.assertEqual(sum("蓝色票据" in n.text for n in notes), 1)
        self.assertEqual(len(self.pushes), 1)
        self.assertIn("东门", self.pushes[0])
