"""A follow-up belongs to the same owner's particular entry, even with equal question numbers."""
import unittest

from eventlab import replay
from eventlab.session import LiveInbox, OwnerInput, Session, Source


class ChoiceIsolationTests(unittest.TestCase):
    def exercise(self, tail, *, mutate=None, captured=False):
        inbox = LiveInbox()
        ports = [OwnerInput(inbox, key) for key in ("desk", "pocket", "new")]
        source = Source(inbox, "inbox")
        source.post("north", 1, "@我 主楼签到交付码 N14")
        source.post("west", 1, "@我 副楼签到交付码 W75")
        steps = [(0, 1, "查来信 主楼"), (1, 1, "查来信 副楼"), *tail]
        notes = []

        def send(i):
            if i == len(steps):
                inbox.close()
                return
            target, seq, question = steps[i]
            ports[target].post(seq, question)

        def reply(note):
            if note.kind == "answer":
                notes.append(note)
                if mutate:
                    mutate(len(notes), ports, source)
                send(len(notes))
            return True

        send(0)
        session = Session(inbox, receiver=reply, track_mail=True, capture=captured)
        # An independent deadline makes a lost answer a test failure, not an endless wait.
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(1) as runner:
            future = runner.submit(session.run, None, max_calls=0)
            try:
                result = future.result(4)
            finally:
                inbox.close()
        self.assertEqual(len(notes), len(steps))
        self.assertEqual(result["calls"], 0)
        if captured:
            self.assertEqual(replay.verify(*replay.snapshot(session)), result)
        return notes

    def test_two_recent_lookups_and_a_fresh_port(self):
        for capture in (False, True):
            with self.subTest(capture=capture):
                notes = self.exercise([(0, 2, "继续查刚才那封"), (2, 1, "刚才那封有更新吗？"),
                                       (1, 2, "刚才那封有更新吗？")], captured=capture)
                self.assertIn("N14", notes[2].text)
                self.assertNotIn("W75", notes[2].text)
                self.assertNotIn("交付码", notes[3].text)
                self.assertIn("W75", notes[4].text)

    def test_update_and_retraction_of_the_first(self):
        def change(i, ports, source):
            if i == 2:
                source.post("north", 2, "@我 主楼签到交付码 N19")
            if i == 3:
                source.post("north", 3, "签收作废")
        notes = self.exercise([(0, 2, "刚才那封有更新吗？"), (0, 3, "继续查刚才那封"),
                               (1, 2, "继续查刚才那封")], mutate=change)
        self.assertIn("N19", notes[2].text)
        self.assertNotIn("交付码", notes[3].text)
        self.assertIn("W75", notes[4].text)

    def test_same_scope_changed_and_back_revokes_both(self):
        def change(i, ports, source):
            if i == 2:
                ports[2].post(1, "/停")
                ports[2].post(2, "/开")
        notes = self.exercise([(0, 2, "继续查刚才那封"), (1, 2, "继续查刚才那封")],
                              mutate=change, captured=True)
        self.assertTrue(all("交付码" not in n.text for n in notes[2:]))

    def test_ambiguous_selection_in_pocket_keeps_desk_choice(self):
        notes = self.exercise([(1, 2, "查来信 交付码"), (0, 2, "继续查刚才那封"),
                               (1, 3, "继续查刚才那封")])
        self.assertIn("N14", notes[3].text)
        self.assertNotIn("交付码", notes[4].text)
