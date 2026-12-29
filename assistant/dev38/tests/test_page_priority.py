"""Use real admissions, acknowledgements and playback. Time advances only on writes and timers."""
from dataclasses import replace
import unittest

from eventlab import replay
from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.devices import MeterSession, MeterSpec
from eventlab.owner import OwnerInput
from eventlab.session import Session


class ClockInbox(AssignmentInbox):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if not self.due(self.now):
            if deadline is None:
                self.close()
            else:
                self.now = max(self.now, deadline)


class PagePriority(unittest.TestCase):
    def exercise(self, mode, *, capture=True):
        rows, seen = {}, []
        box = ClockInbox("owner", {"board": rows.get})
        desk, phone = OwnerInput(box, "desk"), OwnerInput(box, "phone")
        feed = box.tasks("board")
        writing = False

        def offer(n):
            rows[n] = Assignment(1, "owner", "active", "分工" + n, urgent=n in "78",
                                 read=True, push=n != "7" or mode != "denied")
            feed.notify(n)

        def receive(note):
            nonlocal writing
            self.assertFalse(writing)
            writing = True
            ref = getattr(note, "reference", None)
            seen.append((note.origin, ref, note.kind, box.now))
            box.now += 20 if mode == "early" else 220
            if ref == "R6" and note.origin == ("desk", 1):
                offer("7")
                if mode == "pair":
                    offer("8")
                if mode == "mixed":
                    app.open("tank")
                if mode == "pause_before":
                    desk.post(2, "暂停邮件提醒")
            if ref == "R7" and note.kind == "push":
                if mode == "pause_after":
                    desk.post(2, "暂停邮件提醒")
                if mode == "lost":
                    rows["5"] = replace(rows["5"], revision=2, assignee="other")
                if mode == "refused":
                    return False
            if "查看待办 2" in note.text and mode == "follow":
                self.assertEqual(note.origin, ("desk", 1))
                desk.work(2, "查看待办 2")
                phone.work(1, "查看待办 2")
            writing = False
            return True

        args = dict(receiver=receive, work="local", capture=capture, track_mail=True)
        app = (MeterSession(box, {"tank": MeterSpec("储水", "水量", "升", 30, 1, 1000)}, **args)
               if mode == "mixed" else Session(box, **args))
        for n in "123456":
            offer(n)
        desk.work(1, "查看待办")
        if mode == "refused":
            with self.assertRaises(OSError):
                app.run(None, max_calls=0)
            self.assertEqual(app.deliveries, {"answer": 1})
        else:
            report = app.run(None, max_calls=0)
            if capture:
                self.assertEqual(replay.verify(*replay.snapshot(app)), report)
        return seen

    def test_page_scoped_to_original_turn_and_one_preemption(self):
        notes = self.exercise("follow")
        self.assertEqual(notes, self.exercise("follow", capture=False))
        self.assertEqual([r for o, r, *_ in notes if o == ("desk", 1)], ["R6", "R5", "R4", "R3", None])
        self.assertEqual([r for o, r, *_ in notes if o == ("desk", 2)], ["R7", "R2", "R1"])
        # This port explicitly jumped to page 2 of the current seven tasks.
        self.assertEqual([r for o, r, *_ in notes if o == ("phone", 1)], ["R3", "R2", "R1"])
        self.assertEqual(notes[1], (None, "R7", "push", 220))
        pair = self.exercise("pair")
        self.assertEqual([r for _, r, *_ in pair[:7]], ["R6", "R7", "R5", "R4", "R3", None, "R8"])

    def test_pauses_and_per_write_checks(self):
        for mode, expected in (("pause_before", ["R6"]), ("pause_after", ["R6", "R7"])):
            self.assertEqual([r for _, r, *_ in self.exercise(mode) if r], expected)
        self.assertNotIn("R5", [r for _, r, *_ in self.exercise("lost")])
        self.assertNotIn("R7", [r for _, r, *_ in self.exercise("denied")])
        self.exercise("refused")

    def test_existing_window_still_applies(self):
        notes = self.exercise("early")
        self.assertEqual([t for _, r, _, t in notes if r == "R7"], [200])

    def test_unrelated_adapter_in_the_prefix(self):
        self.assertEqual([r for _, r, *_ in self.exercise("mixed")[:6]],
                         ["R6", "R5", "R4", "R3", None, "R7"])
