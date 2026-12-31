"""Reading a replacement and merely gaining access have different consequences.

One lookup in every case. Two sources share the same external ID. Only an
acknowledged output can identify the number a later correction must retire.
"""
import re
import unittest

from eventlab import replay
from eventlab.hub import EventHub, Feed
from eventlab.session import MailCorrections, MailMessage, OwnerInput, Session


class Timeline(EventHub):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.steps and (deadline is None or self.steps[0][0] <= deadline):
            self.now, post = self.steps.pop(0)
            post()
        elif deadline is not None:
            self.now = max(self.now, deadline)
        else:
            self.close()


KEY = "shift-7"
OLD, NEW, SIDE = "校样送到西窗", "校样送到东阁", "名册送到北厅"
R_IDS = re.compile(r"R[0-9]+")


def collect(open_main, final_grant):
    rows, rights, notes, intake = {}, {}, [], []

    def feed(source):
        def permit(person, key, version, purpose):
            return ((person, key, version) == ("lin", KEY, rows[source]["version"])
                    and purpose in rights[source])
        return Feed(lambda key: rows[source] if key == KEY else None, permit)

    hub = Timeline("lin", {s: feed(s) for s in ("press", "hall")})
    owner = OwnerInput(hub, "counter")

    def put(source, version, text, grants, person="lin", state="open"):
        rows[source] = dict(version=version, text=text, participants=(person,), state=state)
        rights[source] = grants
        result, = hub.port(source).notify(KEY)
        intake.append((hub.clock(), source, result.status, result.issue))

    def receive(note):
        notes.append((hub.clock(), note))
        return True

    read, correct = ("read",), ("invalidate",)
    both = read + correct
    full = both + ("push",)
    hub.steps = [
        (0, lambda: put("press", 1, OLD, full)),
        (0, lambda: put("hall", 1, SIDE, full)),
        (100, lambda: put("press", 1, OLD, correct)),
        (200, lambda: put("press", 2, NEW, both)),
        (205, lambda: owner.work(1, "查待办 " + ("校样" if open_main else "名册"))),
        (300, lambda: put("press", 3, "他人改派私文", both if final_grant else read, "other")),
        (400, lambda: put("hall", 2, "完结私文", both, state="done")),
    ]
    app = Session(hub, work="local", track_mail=True, capture=True, window=20, receiver=receive)
    report = app.run(None, max_calls=0)
    return notes, intake, report, replay.verify(*replay.snapshot(app))


class Observed(unittest.TestCase):
    def check_case(self, open_main, final_grant):
        notes, intake, report, replayed = collect(open_main, final_grant)
        self.assertEqual(report, replayed)
        self.assertEqual(report["calls"], 0)
        self.assertFalse(any(s == "unresolved" or issue for _, _, s, issue in intake), intake)
        bodies, early, moved, done = {}, [], [], []
        for at, note in notes:
            self.assertNotRegex(note.text, "私文|他人改派|other")
            ids = R_IDS.findall(note.text)
            marks = [s for s in ("西窗", "东阁", "北厅") if s in note.text]
            if isinstance(note, MailMessage) and note.mail_status == "current":
                if at < 100:
                    self.assertEqual((note.kind, note.origin), ("push", None))
                    self.assertEqual(len(marks), 1)
                    name = marks[0]
                    self.assertIn(name, ("西窗", "北厅"))
                    expected = OLD if name == "西窗" else SIDE
                else:
                    self.assertTrue(205 <= at < 300, notes)
                    self.assertEqual((note.kind, note.origin), ("answer", ("counter", 1)))
                    expected, name = (NEW if open_main else SIDE), "查阅"
                    self.assertEqual(marks, ["东阁" if open_main else "北厅"])
                self.assertNotIn(name, bodies)
                self.assertIn(expected, note.text)
                self.assertIn(note.reference, ids)
                bodies[name] = note.reference
                linked = set(ids) - {note.reference}
                if note.previous is not None:
                    self.assertIn(note.previous, linked)
                if linked:
                    self.assertTrue(name == "查阅" and open_main)
                    self.assertEqual(linked, {bodies["西窗"]})
                    early.append(bodies["西窗"])
                continue

            # Standalone corrections may group references. Check the visible
            # text as well as structured links. No source body may ride along.
            self.assertFalse(marks, note)
            if isinstance(note, (MailCorrections, MailMessage)):
                self.assertEqual(note.mail_status, "unavailable")
                refs = note.references if isinstance(note, MailCorrections) else (note.reference,)
                self.assertCountEqual(ids, refs)
                self.assertGreaterEqual(at, 200, notes)
                bucket = early if at < 300 else moved if at < 400 else done
                bucket.extend(refs)
            else:
                self.assertFalse(ids or note.kind == "push", note)

        self.assertEqual(set(bodies), {"西窗", "北厅", "查阅"}, notes)
        old, side, read = (bodies[k] for k in ("西窗", "北厅", "查阅"))
        self.assertNotEqual(old, side)
        self.assertIn(early, ([], [old]), notes)
        if open_main:
            self.assertNotIn(read, (old, side))
            # An actual new receipt can replace the old one inline, or a
            # standalone correction may already have dealt with the old one.
            self.assertEqual(moved, [read] if final_grant else [], notes)
            self.assertEqual(done, [side], notes)
        else:
            # Without a read, the old number must be covered exactly once,
            # at replacement or at handoff. An unseen number never qualifies.
            self.assertNotEqual(read, old)
            self.assertEqual(early + moved, [old], notes)
            self.assertEqual(done, [read], notes)

    def test_actual_receipt_and_final_grant(self):
        for opened, grant in ((False, True), (True, True), (True, False)):
            with self.subTest(open_main=opened, final_grant=grant):
                self.check_case(opened, grant)


if __name__ == "__main__":
    unittest.main()
