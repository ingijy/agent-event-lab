"""A rights change must neither retire current work nor mask a later cancellation."""
from types import MappingProxyType
import unittest

from eventlab.hub import EventHub, Feed
from eventlab.owner import OwnerInput
from eventlab.session import Session
from eventlab import replay


class Timeline(EventHub):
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


class RightsAndOutcome(unittest.TestCase):
    def observe(self, hold, action):
        source = {"doc": MappingProxyType(dict(version=1, participants=("liu",), text="请核对校样"))}
        seen = []

        def allow(person, key, version, purpose):
            return (person == "liu" and key == "doc" and version == source[key]["version"]
                    and (box.now < 150 or purpose == "invalidate"))

        box = Timeline("liu", {"studio": Feed(source.get, allow)})
        owner, port = OwnerInput(box), box.port("studio")
        port.notify("doc")

        def change():
            if action == "replacement":
                source["doc"] = MappingProxyType(dict(version=2, participants=("liu",), text="受限意见"))
            port.notify("doc")

        def settle():
            if action == "grant_only":
                return
            source["doc"] = MappingProxyType(dict(version=3, participants=("liu",), text="撤下原因", state="done"))
            port.notify("doc")

        box.steps = [(150, change), (400, settle)]
        if hold:
            box.steps.insert(0, (100, lambda: owner.work(1, "暂停事项提醒")))
            box.steps.insert(2, (300, lambda: owner.work(2, "恢复全部事项提醒")))
        app = Session(box, work="local", window=20, receiver=lambda n: seen.append(n) is None,
                      capture=True, track_mail=True)
        report = app.run(None, max_calls=0)
        self.assertEqual(report, replay.verify(*replay.snapshot(app)))
        self.assertEqual(report["calls"], 0)
        self.assertNotIn("受限意见", str(seen))
        self.assertNotIn("撤下原因", str(seen))
        notices = [n for n in seen if n.kind == "push"]
        self.assertIn("请核对校样", notices[0].text)
        self.assertTrue(all(n.reference == "R1" for n in notices))
        return [n.at for n in notices[1:]]

    def test_lost_read_and_push_are_not_a_business_cancellation(self):
        for paused in (False, True):
            with self.subTest(paused=paused):
                self.assertEqual(self.observe(paused, "grant_only"), [])
                self.assertEqual(self.observe(paused, "later_closed"), [410])

    def test_changed_instruction_can_still_invalidate_an_old_reference(self):
        # An immediate revision can invalidate the old text without revealing
        # the new one. A resumed retirement requires positive evidence of closure.
        self.assertEqual(self.observe(False, "replacement"), [160])
        self.assertEqual(self.observe(True, "replacement"), [410])
