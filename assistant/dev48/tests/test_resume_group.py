"""Reconcile previously delivered work in bounded writes, never by matching bodies."""
from dataclasses import replace
import unittest

from eventlab import replay
from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.owner import OwnerInput
from eventlab.session import MailCorrections, Session


OPEN = Assignment(1, "u", "active", "相同的旧正文", push=True)
CLOSED = Assignment(2, None, "cancelled", "不应带回的正文", invalidate=True)
MUTE, ENABLE = "暂停事项提醒", "恢复全部事项提醒"


class Queue(AssignmentInbox):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.steps and (deadline is None or self.steps[0][0] <= deadline):
            self.now, action = self.steps.pop(0)
            action()
        elif deadline is not None:
            self.now = max(self.now, deadline)
        else:
            self.close()


class Desk:
    def __init__(self, size=8, *, on_write=None, on_check=None):
        self.rows = {str(i): OPEN for i in range(1, size + 1)}
        self.notes = []

        def current(key):
            if on_check and self.box.now >= 300:
                on_check(self, key)
            return self.rows[key]

        def receive(note):
            self.notes.append(note)
            if on_write:
                return on_write(self, note)
            return True

        self.box = Queue("u", {"rack": current})
        self.owner = OwnerInput(self.box)
        self.port = self.box.tasks("rack")
        self.app = Session(self.box, work="local", window=20, receiver=receive,
                           capture=True, track_mail=True)
        for key in self.rows:
            self.port.notify(key)

        def changes():
            for key in self.rows:
                self.rows[key] = CLOSED
                self.port.notify(key)

        self.box.steps = [(100, lambda: self.owner.work(1, MUTE)), (150, changes),
                          (300, lambda: self.owner.work(2, ENABLE))]

    def revoke(self, key):
        self.rows[key] = replace(CLOSED, revision=3, invalidate=False)

    def run(self):
        result = self.app.run(None, max_calls=0)
        self.capture = replay.snapshot(self.app)
        if replay.verify(*self.capture) != result:
            raise AssertionError("replay differs")
        return [n for n in self.notes if n.kind == "push" and n.label == "更正"]


class BundledReceiptTest(unittest.TestCase):
    def test_each_number_refers_to_a_real_receipt_and_is_retired_once(self):
        d = Desk(19)
        rows = d.run()
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0].reference, "R1")
        self.assertTrue(all(type(r) is MailCorrections for r in rows[1:]))
        refs = [r for n in rows[1:] for r in n.references]
        self.assertEqual(refs, [f"R{i}" for i in range(2, 20)])
        self.assertEqual(d.app.summary()["alerts"], 19 + len(rows))
        self.assertFalse(d.app.state.changes.shown or d.app.work.shown)
        for n in rows[1:]:
            self.assertLessEqual(len(n.references), 8)
            self.assertIn("、".join(n.references), n.text)
            self.assertNotIn("正文", n.text)

    def test_recheck_after_write_and_while_assembling(self):
        def receive(d, note):
            if getattr(note, "reference", None) == "R1" and note.label == "更正":
                d.revoke("2")
            return True

        def check(d, key):
            if key == "6":
                d.revoke("3")
        d = Desk(on_write=receive, on_check=check)
        rows = d.run()
        self.assertEqual([n.references for n in rows[1:]], [("R4", "R5", "R6", "R7", "R8")])
        self.assertNotIn("正文", str(rows))

    def test_new_owner_pause_during_validation_cancels_whole_prepared_group(self):
        once = []
        def check(d, key):
            if key == "5" and not once:
                once.append(d.owner.work(3, MUTE))
        d = Desk(on_check=check)
        d.box.steps.append((400, lambda: d.owner.work(4, ENABLE)))
        rows = d.run()
        self.assertEqual([n.at for n in rows], [300, 400, 400])
        self.assertEqual([rows[0].reference, rows[1].reference], ["R1", "R2"])
        self.assertEqual(len(rows[2].references), 6)
        self.assertEqual(len(once), 1)

    def test_new_revision_before_commit_is_not_retired_with_its_neighbours(self):
        once = []
        def check(d, key):
            if key == "4" and not once:
                once.append(True)
                d.rows["2"] = replace(OPEN, revision=3, text="恢复有效")
                d.port.notify("2")
        d = Desk(on_check=check)
        notices = d.run()
        self.assertEqual(notices[1].references, tuple("R"+str(n) for n in range(3, 9)))
        self.assertTrue(any("恢复有效" in n.text for n in d.notes if n.kind == "push"))

    def test_refused_write_retains_each_unconfirmed_reference(self):
        d = Desk(on_write=lambda _, note: type(note) is not MailCorrections)
        with self.assertRaises(OSError):
            d.run()
        self.assertEqual(len(d.app.state.changes.shown), 7)
        self.assertEqual(len(d.app.work.shown), 7)
        self.assertEqual(d.app.deliveries["push"], 9)
