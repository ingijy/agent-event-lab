"""Owner choices and actual receiver writes, with synthetic mail and a logical clock."""
import unittest

from eventlab.session import LiveInbox, MailMessage, OwnerInput, Session, Source


BOOK = ("book", 1, "@我 取书到北馆。")
FILM = ("film", 1, "@我 取片到南馆。")
NARROW = "只提醒地点变更"


class TimedInbox(LiveInbox):
    """Each step is one owner turn or one incoming letter at a distinct millisecond."""
    now = 0

    def __init__(self, steps):
        super().__init__()
        self.steps = list(steps)
        self.owner = OwnerInput(self)

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if active:
            raise AssertionError("Unexpected model work")
        if self.steps and (deadline is None or self.steps[0][0] <= deadline):
            self.now, row = self.steps.pop(0)
            if isinstance(row, str):
                self.owner.post(self.now, row)
            else:
                Source(self, "inbox").post(*row)
            if not self.steps:
                self.close()
        elif deadline is not None:
            if deadline <= self.now:
                raise AssertionError("Clock stalled")
            self.now = deadline


class ConsentChoices(unittest.TestCase):
    def deliver(self, *steps, **options):
        notes = []
        app = Session(TimedInbox(steps), receiver=lambda n: notes.append(n) is None, **options)
        stats = app.run(None, max_calls=0)
        self.assertEqual((stats["received"], stats["calls"]), (len(steps), 0))
        return [n for n in notes if n.kind == "answer"], [n for n in notes if n.kind == "push"]

    def test_temporary_resume_needs_an_explicit_duration(self):
        for request in ("暂时恢复全部提醒", "全部提醒暂时帮我打开", "临时开启所有提醒"):
            with self.subTest(request=request):
                answers, pushes = self.deliver((1, NARROW), (10, request), (20, "/查"), (30, BOOK))
                self.assertFalse(pushes)
                help_text, status = answers
                self.assertIn(NARROW, status.text)
                self.assertRegex(help_text.text, r"(?:未|没|不).{0,5}(?:改|变|开|恢复)|保持|沿用|仍按")
                self.assertRegex(help_text.text, r"接下来.{1,6}(?:秒|分钟)")

    def test_explicit_resume_expires_back_to_the_previous_filter(self):
        answers, pushes = self.deliver((1, NARROW), (10, "接下来2秒恢复全部提醒"), (20, BOOK),
                                       (2009, "/查"), (2010, "/查"), (2011, FILM))
        before, at_expiry = answers
        self.assertIn("所有提醒", before.text)
        self.assertIn(NARROW, at_expiry.text)
        self.assertEqual([p.text for p in pushes], [BOOK[2]])

    def lookup(self, question, *, mute=True, checked=True):
        steps = [(1, "/停"), (10, BOOK), (20, "/开")] if mute else [(10, BOOK)]
        check = (lambda key, seq, purpose: True) if checked else None
        answers, pushes = self.deliver(*steps, (600, FILM), (1200, question),
                                       track_mail=True, check_mail=check)
        self.assertEqual([p.reference for p in pushes], ["R2"] if mute else ["R1", "R2"])
        answer, = answers
        return answer

    def test_checked_number_collision_asks_for_R_without_either_body(self):
        answer = self.lookup("查看来信 1")
        self.assertNotIsInstance(answer, MailMessage)
        self.assertNotRegex(answer.text, "取书|北馆|取片|南馆")
        self.assertIn("R", answer.text)

    def test_explicit_reference_selects_only_the_requested_original(self):
        for question, reference, letter, other in (("回查来信 R1", "R1", BOOK, FILM),
                                                    ("查看来信 R2", "R2", FILM, BOOK)):
            with self.subTest(question=question):
                answer = self.lookup(question)
                self.assertEqual(answer.reference, reference)
                self.assertIn(letter[2], answer.text)
                self.assertNotIn(other[2], answer.text)

    def test_unchecked_or_matching_numbers_keep_the_reminder_lookup(self):
        for mute, checked, reference, letter in ((True, False, "R2", FILM), (False, True, "R1", BOOK)):
            with self.subTest(mute=mute, checked=checked):
                answer = self.lookup("查看来信 1", mute=mute, checked=checked)
                self.assertEqual(answer.reference, reference)
                self.assertIn(letter[2], answer.text)
