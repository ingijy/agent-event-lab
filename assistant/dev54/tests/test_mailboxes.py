"""Two hosts share a queue, never a local identity or a grant."""
import unittest

from eventlab.replay import snapshot, verify
from eventlab.session import Mailboxes, MailMessage, OwnerInput, Session, Source


EAST = "@我 银河图册放在甲楼"
WEST = "@我 星尘索引放在乙楼"


class TimedMailboxes(Mailboxes):
    """Deliver one optional second batch after the first notification window."""
    now = 0
    later = None

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if active:
            raise AssertionError("unexpected model work")
        if self.due(self.now):
            return
        if self.later is not None and (deadline is None or deadline >= 100):
            self.now = 100
            self.later()
            self.later = None
            self.close()
        elif deadline is not None:
            if deadline <= self.now:
                raise AssertionError("clock stalled")
            self.now = deadline


class MailboxTests(unittest.TestCase):
    def deliver(self, box, later=None):
        if later is None:
            box.close()
        else:
            box.later = later
        notes = []
        app = Session(box, allow_once=True, track_mail=True, window=40, capture=True,
                      receiver=lambda note: notes.append(note) is None)
        result = app.run(None, max_calls=0)
        self.assertEqual(result["conflicts"], 0)
        self.assertEqual(result, verify(*snapshot(app)))
        return [n for n in notes if n.kind in ("answer", "push")]

    def test_same_number_independent_reads_pushes_and_withdrawals(self):
        for revision in (1, 7):
            with self.subTest(west_revision=revision):
                east, west = [], []

                def check_east(key, seq, purpose):
                    east.append((key, seq, purpose))
                    return purpose == "read"

                def check_west(key, seq, purpose):
                    west.append((key, seq, purpose))
                    return purpose in ("push", "invalidate")

                box = TimedMailboxes({"east": check_east, "west": check_west},
                                     capacity=4, reserve=2)
                a, b = box.mailbox("east"), box.mailbox("west")
                owner = OwnerInput(box)
                a.post("manual", 7, EAST)
                b.post("manual", revision, WEST)
                owner.post(1, "只查一次来信 银河", timeout=0)
                owner.post(2, "只查一次来信 星尘", timeout=0)

                def withdraw():
                    a.post("manual", 8, "撤回")
                    b.post("manual", revision + 1, "撤回")

                read, denied, push, correction = self.deliver(box, withdraw)
                self.assertEqual([read.kind, denied.kind, push.kind, correction.kind],
                                 ["answer", "answer", "push", "push"])
                self.assertIn(EAST, read.text)
                self.assertNotIsInstance(denied, MailMessage)
                self.assertNotRegex(denied.text, "甲楼|乙楼|R[0-9]+")
                self.assertIn(WEST, push.text)
                self.assertNotEqual(read.reference, push.reference)
                self.assertEqual((correction.reference, correction.mail_status),
                                 (push.reference, "unavailable"))
                self.assertNotRegex(correction.text, "甲楼|乙楼")
                self.assertEqual(east, [("manual", 7, "read"), ("manual", 8, "invalidate")])
                self.assertEqual(west, [("manual", revision, "read"), ("manual", revision, "push"),
                                        ("manual", revision + 1, "invalidate")])

    def test_only_redelivery_by_the_refused_host_can_retry(self):
        for retry in (False, True):
            with self.subTest(retry=retry):
                box = TimedMailboxes({"east": lambda *args: box.clock() >= 100,
                                      "west": lambda *args: True})
                a, b = box.mailbox("east"), box.mailbox("west")
                a.post("gate", 1, EAST, issued=0)
                b.post("gate", 1, WEST, issued=0)

                def resend():
                    b.post("gate", 1, WEST, issued=0)
                    if retry:
                        a.post("gate", 1, EAST, issued=0)
                        a.post("gate", 1, EAST, issued=0)

                notes = self.deliver(box, resend)
                self.assertEqual(len(notes), 1 + int(retry))
                self.assertIn(WEST, notes[0].text)
                if retry:
                    self.assertIn(EAST, notes[1].text)

    def test_separator_in_both_names_cannot_merge_two_items(self):
        for sep in ("_", "-"):
            with self.subTest(separator=sep):
                # Joining each pair with sep would produce the same string.
                left, right = "a_1-", "a_1-" + sep + "b-2_"
                first, second = "b-2_" + sep + "c_3-", "c_3-"
                box = TimedMailboxes({left: lambda *args: False,
                                      right: lambda k, s, p: (k, s, p) == (second, 1, "push")})
                box.mailbox(left).post(first, 1, EAST)
                box.mailbox(right).post(second, 1, WEST)
                note, = self.deliver(box)
                self.assertIn(WEST, note.text)
                self.assertNotIn(EAST, note.text)

    def test_raw_inbox_and_override_rejected_other_sources_still_work(self):
        box = TimedMailboxes({"east": lambda *args: False})
        with self.assertRaises((ValueError, TypeError)):
            Source(box, "inbox").post("letter", 1, EAST)
        with self.assertRaises((ValueError, TypeError)):
            box.post("inbox", "letter", 1, EAST)
        with self.assertRaises((ValueError, TypeError)):
            Session(box, check_mail=lambda *args: True)
        self.assertEqual(box.status()["accepted"], 0)
        box.mailbox("east").post("gate", 1, EAST)
        Source(box, "organizer").post("gate", 1, "南门")
        note, = self.deliver(box)
        self.assertIn("南门", note.text)
        self.assertNotIn(EAST, note.text)
