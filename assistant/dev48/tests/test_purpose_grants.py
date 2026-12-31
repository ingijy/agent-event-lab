"""A live read may survive a change to another grant. Check actual writes and replay."""
import unittest

from eventlab import replay
from eventlab.hub import EventHub, Feed
from eventlab.session import OwnerInput, Session


class TestPurposeGrants(unittest.TestCase):
    def setUp(self):
        self.rows = {"a": dict(version=1, participants=["lin"], text="绿牌")}
        self.rights = {"read", "push", "invalidate", "status"}

        def permit(person, key, version, purpose):
            return (person == "lin" and self.rows[key]["version"] == version
                    and purpose in self.rights)

        self.box = EventHub("lin", {"store": Feed(self.rows.get, permit)})
        self.port = self.box.port("store")
        self.owner = OwnerInput(self.box)

    def collect(self, after=None):
        notes = []

        def receive(note):
            notes.append(note)
            if after:
                after(note)
            return True

        app = Session(self.box, work="local", track_mail=True, capture=True,
                      window=10, receiver=receive)
        self.box.close()
        result = app.run(None, max_calls=0)
        self.assertEqual(result, replay.verify(*replay.snapshot(app)))
        return notes

    def test_same_receipt_when_only_other_grants_differ(self):
        self.owner.work(1, "暂停事项提醒")
        self.port.notify("a")
        for seq, line in enumerate(("查看待办", "R1", "查看待办", "R1", "R1", "查看待办"), 2):
            self.owner.work(seq, line)

        def after(note):
            if note.input_seq == 2:
                self.rights = {"invalidate"}
            elif note.input_seq == 3:
                self.rights = {"read", "invalidate"}  # push still off
            elif note.input_seq == 5:
                self.rights = {"read", "push"}        # invalidate off
            elif note.input_seq == 6:
                self.rights = {"read"}

        notes = self.collect(after)
        self.assertFalse(any(n.kind == "push" for n in notes))
        self.assertEqual([(n.input_seq, n.reference) for n in notes if "绿牌" in n.text],
                         [(i, "R1") for i in (2, 4, 5, 6, 7)])
        self.assertEqual([n.input_seq for n in notes if n.kind == "notice"], [1, 3])

    def test_no_unannounced_body_or_role_or_prerequisite_change(self):
        self.rows["a"]["requires"] = [["store", "p"]]
        self.rows["p"] = dict(version=1, state="done")
        self.port.refresh(["p", "a"])
        self.rights.discard("push")
        for seq in range(1, 5):
            self.owner.work(seq, "查看待办")

        def after(note):
            if note.input_seq == 1:
                self.rights.discard("status")
            elif note.input_seq == 2:
                self.rights.add("status")
                self.rows["a"]["text"] = "黄牌"  # same version conflict
            elif note.input_seq == 3:
                self.rows["a"].update(version=2, participants=["other"])

        notes = self.collect(after)
        self.assertEqual([n.input_seq for n in notes if "绿牌" in n.text], [1])
        self.assertNotIn("黄牌", str(notes))
        self.assertEqual([n.input_seq for n in notes if n.kind == "notice"], [2, 3, 4])

    def test_read_cannot_release_a_queued_push(self):
        self.port.notify("a")
        self.rights.remove("push")
        self.assertFalse(any(n.kind == "push" for n in self.collect()))

    def test_read_cannot_authorize_a_replacement_link(self):
        self.rights.remove("push")
        self.port.notify("a")
        self.owner.work(1, "查看待办")
        notes = []

        def receive(note):
            notes.append(note)
            if len(notes) == 1:
                try:
                    self.rows["a"].update(version=2, text="黄牌")
                    self.port.notify("a", timeout=0)
                    self.rights.remove("invalidate")
                    self.owner.work(2, "查看待办")
                finally:
                    self.box.close()
            return True

        app = Session(self.box, work="local", track_mail=True, capture=True,
                      window=100, receiver=receive)
        result = app.run(None, max_calls=0)
        self.assertEqual(result, replay.verify(*replay.snapshot(app)))
        self.assertEqual([(n.reference, n.previous) for n in notes if n.kind == "answer"],
                         [("R1", None), ("R2", None)])
        self.assertIn("黄牌", notes[-1].text)
        self.assertNotIn("R1", notes[-1].text)
        self.assertFalse(any(n.kind == "push" for n in notes))
