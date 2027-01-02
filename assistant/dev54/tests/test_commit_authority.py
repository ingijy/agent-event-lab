"""What the receiver writes when work changes during local preparation."""
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import replace
import unittest

from eventlab import replay
from eventlab.assignments import AssignmentInbox
from eventlab.owner import OwnerInput
from eventlab.session import Session
from test_recovery_groups import Queue, OPEN, CLOSED, MUTE, ENABLE


class CommitAuthority(unittest.TestCase):
    def scenario(self, change, batch, *, prepare=True):
        rows = {key: OPEN for key in ("a", "b", "c")}
        box = Queue("u", {"office": rows.get})
        port = box.tasks("office")
        owner = OwnerInput(box)
        notes = []
        prepared = False
        inside = False

        def ready():
            nonlocal prepared
            if box.now < 300 or prepared:
                return
            prepared = True
            if change == "pause":
                owner.work(3, MUTE)
                box.steps.append((400, lambda: owner.work(4, ENABLE)))
                return
            if change == "denied":
                rows["a"] = replace(CLOSED, revision=3, invalidate=False)
            else:
                text = "修改后的工作" if change == "amend" else OPEN.text
                rows["a"] = replace(OPEN, revision=3, text=text)
            if change == "notify_later":
                box.steps.append((370, lambda: port.notify("a")))
            else:
                port.notify("a")

        @contextmanager
        def commit():
            nonlocal inside
            self.assertFalse(inside)
            ready()
            inside = True
            try:
                yield
            finally:
                inside = False

        def receive(note):
            if note.kind == "push":
                self.assertEqual(inside, prepare)
                if not prepare and note.label == "更正":
                    ready()
                notes.append(note)
            return True

        session = Session(box, work="local", receiver=receive, track_mail=True, capture=True,
                          group_resume=batch, window=20, mail_commit=commit if prepare else None)
        for key in rows:
            port.notify(key)

        def move():
            for key in rows:
                rows[key] = CLOSED
                port.notify(key)

        box.steps = [(100, lambda: owner.work(1, MUTE)), (150, move), (300, lambda: owner.work(2, ENABLE))]
        result = session.run(None, max_calls=0)
        self.assertEqual(result, replay.verify(*replay.snapshot(session)))
        self.assertTrue(prepared)
        self.assertFalse(inside)
        self.assertEqual(len(notes), result["alerts"])
        return notes[3:]

    def test_change_inside_unguarded_writer_still_needs_a_replacement(self):
        notes = self.scenario("return", True, prepare=False)
        self.assertIn("R1", notes[0].references)
        self.assertIn(OPEN.text, notes[1].text)

    def test_final_check_is_after_preparation(self):
        for batch in (False, True):
            for case in ("return", "notify_later", "denied", "amend", "pause"):
                with self.subTest(batch=batch, case=case):
                    notes = self.scenario(case, batch)
                    stops = [n for n in notes if n.label == "更正"]
                    ids = [ref for n in stops for ref in
                           (n.references if hasattr(n, "references") else (n.reference,))]
                    self.assertCountEqual(ids, ["R1", "R2", "R3"] if case == "pause" else ["R2", "R3"])
                    if case == "pause":
                        self.assertTrue(all(n.at >= 400 for n in notes))
                    self.assertEqual(len(notes) - len(stops), int(case == "amend"))
                    if case == "amend":
                        self.assertEqual(sum("修改后的工作" in n.text for n in notes), 1)

    def test_current_push_denied_during_preparation_is_never_visible(self):
        rows = {"a": OPEN}
        box = AssignmentInbox("u", {"office": rows.get})
        notes = []

        @contextmanager
        def commit():
            rows["a"] = CLOSED
            yield

        box.tasks("office").notify("a")
        box.close()
        s = Session(box, receiver=lambda n: notes.append(n) is None,
                    track_mail=True, mail_commit=commit, capture=True)
        result = s.run(None, max_calls=0)
        self.assertEqual(notes, [])
        self.assertEqual(result, replay.verify(*replay.snapshot(s)))

    def test_a_suppressing_context_is_not_a_receipt(self):
        box = AssignmentInbox("u", {"office": lambda key: OPEN})
        box.tasks("office").notify("a")
        box.close()
        s = Session(box, track_mail=True, receiver=lambda n: False,
                    mail_commit=lambda: suppress(OSError))
        with self.assertRaises(OSError):
            s.run(None, max_calls=0)
        self.assertEqual(s.deliveries, {})

    def test_no_implicit_grant(self):
        box = AssignmentInbox("u", {"office": lambda key: OPEN})
        with self.assertRaises(ValueError):
            Session(box, mail_commit=nullcontext)
        with self.assertRaises(TypeError):
            Session(box, track_mail=True, mail_commit=True)
        box.close()
