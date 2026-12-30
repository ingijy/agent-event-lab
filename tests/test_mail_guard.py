"""Local source checks at the last read/push boundary, without models or capture."""
import unittest

from eventlab.session import LiveInbox, MailMessage, OwnerInput, Session, Source


MAIL = ("film", 7, "@我 胶片暂存杏坛楼")
ONCE = "只查一次来信 胶片"
CASES = (("read", ("/停", MAIL, ONCE)), ("push", (MAIL,)))
METHODS = ("rule_first", "focus")


class Port(LiveInbox):
    now = 0
    head = next_head = MAIL[1]

    def clock(self):
        return self.now

    def read_boundary(self):
        # Only the trusted upstream index changes. No revision enters this queue.
        self.head = self.next_head
        return super().read_boundary()

    def pause(self, active, deadline):
        if active:
            raise AssertionError("unexpected model work")
        if deadline is not None and deadline < 1000:
            if deadline <= self.now:
                raise AssertionError("clock stalled")
            self.now = deadline
        elif self.live():
            self.now = 1000
            Source(self, "organizer").post("gate", 1, "南门")
            self.close()
        elif deadline is not None:
            self.now = deadline


class MailGuard(unittest.TestCase):
    def trial(self, method, rows, decision=True, *, advance=False, later=False, refuse=False):
        box = Port()
        if advance:
            box.next_head += 1
        owner = OwnerInput(box)
        for i, row in enumerate(rows, 1):
            if isinstance(row, str):
                owner.post(i, row)
            else:
                Source(box, "inbox").post(*row)
        if not later:
            box.close()
        self.checks, self.notes = [], []

        def check(key, seq, purpose):
            self.checks.append((key, seq, purpose, box.head))
            if isinstance(decision, Exception):
                raise decision
            if seq != box.head:
                return False
            return decision(purpose) if callable(decision) else decision

        def receive(note):
            self.notes.append(note)
            return not (refuse and isinstance(note, MailMessage))

        self.app = Session(box, method, track_mail=True, allow_once=True,
                           check_mail=check, receiver=receive)
        if refuse:
            with self.assertRaises(OSError):
                self.app.run(None, max_calls=0)
        else:
            stats = self.app.run(None, max_calls=0)
            self.assertEqual(stats["visible"], len(self.notes))
            self.assertEqual(stats["alerts"], sum(n.kind == "push" for n in self.notes))
        self.answers = [n for n in self.notes if n.kind == "answer"]
        self.pushes = [n for n in self.notes if n.kind == "push"]

    def withheld(self, purpose):
        self.assertFalse(self.pushes or self.app.state.changes.shown or self.app.seen)
        self.assertEqual(len(self.answers), int(purpose == "read"))
        self.assertTrue(all(n.text.strip() for n in self.answers))
        self.assertFalse(any(isinstance(n, MailMessage) for n in self.notes))
        self.assertNotRegex(str(self.notes), r"杏坛楼|R[0-9]+|private-detail")

    def test_only_literal_true_releases_a_body(self):
        for purpose, rows in CASES:
            for result in (False, None, 1, "yes", RuntimeError("private-detail")):
                with self.subTest(purpose=purpose, result=result):
                    self.trial("rule_first", rows, result)
                    self.assertEqual(set(self.checks), {("film", 7, purpose, 7)})
                    self.withheld(purpose)

    def test_version_changes_after_admission_before_write(self):
        for method in METHODS:
            for purpose, rows in CASES:
                with self.subTest(method=method, purpose=purpose):
                    self.trial(method, rows)
                    self.assertEqual(set(self.checks), {("film", 7, purpose, 7)})
                    note, = self.answers + self.pushes
                    self.assertEqual(note.kind, "answer" if purpose == "read" else "push")
                    self.assertIsInstance(note, MailMessage)
                    self.assertIn(MAIL[2], note.text)
                    self.trial(method, rows, advance=True)
                    self.assertIn(("film", 7, purpose, 8), self.checks)
                    self.withheld(purpose)

    def test_denied_read_does_not_acknowledge_an_allowed_push(self):
        for method in METHODS:
            with self.subTest(method=method):
                self.trial(method, (MAIL, ONCE), lambda purpose: purpose == "push")
                answer, = self.answers
                self.assertNotIsInstance(answer, MailMessage)
                self.assertNotRegex(answer.text, r"杏坛楼|R[0-9]+")
                push, = self.pushes
                self.assertIn(MAIL[2], push.text)
                self.assertEqual(set(self.checks), {("film", 7, "read", 7), ("film", 7, "push", 7)})

    def test_failed_check_does_not_stop_later_non_mail_notification(self):
        for method in METHODS:
            with self.subTest(method=method):
                self.trial(method, (MAIL,), OSError("private-detail"), later=True)
                self.assertEqual(set(self.checks), {("film", 7, "push", 7)})
                push, = self.pushes
                self.assertIn("南门", push.text)
                self.assertNotRegex(str(self.notes), "杏坛楼|private-detail")
                self.assertFalse(self.app.state.changes.shown)

    def test_source_approval_is_not_a_receiver_receipt(self):
        for purpose, rows in CASES:
            with self.subTest(purpose=purpose):
                self.trial("rule_first", rows, refuse=True)
                self.assertEqual(set(self.checks), {("film", 7, purpose, 7)})
                attempted, = self.answers + self.pushes
                self.assertIn(MAIL[2], attempted.text)
                self.assertFalse(self.app.state.changes.shown or self.app.seen)
                self.assertEqual(self.app.summary()["visible"], len(self.notes) - 1)


if __name__ == "__main__":
    unittest.main()
