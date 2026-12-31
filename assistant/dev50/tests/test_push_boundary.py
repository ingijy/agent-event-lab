"""Synthetic serial receiver, no sleep and no model. Reverify the standard capture."""
import unittest

from eventlab import replay
from eventlab.hub import EventHub, Feed
from eventlab.session import OwnerInput, Session


class ClockHub(EventHub):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if not self.due(self.now):
            if deadline is None:
                self.close()
            else:
                self.now = max(self.now, deadline)


class PushBoundaryTest(unittest.TestCase):
    def exercise(self, scenario):
        table, denied, writes = {}, set(), []
        normal = ["甲件（正文自称紧急）", "乙件", "丙件", "丁件", "戊件"]
        feed = Feed(table.get, lambda who, key, version, purpose: key not in denied)
        box = ClockHub("owner", {"one": feed})
        owner = OwnerInput(box)
        busy = False

        def post(key, text, **extra):
            table[key] = dict(text=text, version=table.get(key, {}).get("version", 0) + 1,
                              participants=["owner"], **extra)
            box.port("one").notify(key)

        def receive(note):
            nonlocal busy
            self.assertFalse(busy)
            busy = True
            start = box.now
            box.now += 3
            # A callback can post, never invoke a second dispatch or receiver.
            if scenario != "same_window":
                if not writes:
                    post("rush", "换线", due=0)
                if len(writes) == 2:
                    if scenario == "revoke":
                        denied.add("rush")
                    elif scenario == "pause":
                        owner.post(1, "/停")
                    elif scenario == "cancel":
                        post("rush", "", state="cancelled")
                    elif scenario == "replace":
                        post("rush", "新安排", due=0)
                if scenario == "correct" and "换线" in note.text:
                    post("rush", "", state="cancelled")
            box.now += 3
            busy = False
            writes.append((start, note))
            return True

        app = Session(box, work="local", track_mail=True, capture=True, receiver=receive, window=20)
        for i, text in enumerate(normal):
            post(f"n{i}", text)
        if scenario == "same_window":
            post("rush", "换线", due=0)
        summary = app.run(None, max_calls=0)
        events, capture = replay.snapshot(app)
        self.assertEqual(replay.verify(events, capture), summary)
        visible = [(at, note) for at, note in writes if note.kind == "push"]
        texts = [note.text for _, note in visible]
        expected = normal[:3] if scenario == "pause" else normal
        self.assertEqual([x for t in texts for x in normal if x in t], expected)
        return visible

    def test_held_resume_at_first_eligible_boundary(self):
        writes = self.exercise("correct")
        # The rush is admitted at 13, eligible at 23. A write spans 22..28.
        self.assertEqual(writes[3][0], 28)
        self.assertIn("换线", writes[3][1].text)
        self.assertEqual(len(writes), 7)
        last = writes[-1][1]
        self.assertEqual(last.mail_status, "unavailable")
        self.assertEqual(last.reference, writes[3][1].reference)

    def test_priority_is_not_text(self):
        writes = self.exercise("same_window")
        self.assertIn("换线", writes[0][1].text)
        self.assertEqual(len(writes), 6)

    def test_permission_and_newer_inputs_win(self):
        for change in ("revoke", "pause", "cancel", "replace"):
            with self.subTest(change=change):
                writes = self.exercise(change)
                self.assertTrue(all("换线" not in w.text for _, w in writes))
                self.assertEqual(sum("新安排" in w.text for _, w in writes), int(change == "replace"))


if __name__ == "__main__":
    unittest.main()
