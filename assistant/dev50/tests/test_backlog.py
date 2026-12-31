"""Deterministic continuously replenished input with the ordinary receiver."""
from dataclasses import replace
import unittest

from eventlab import replay
from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.session import Source


TEXT = "确认借阅范围"
WORK = Assignment(1, "u", "active", TEXT, push=True, urgent=True)


class Traffic(AssignmentInbox):
    """Arrival occurs only after the previous consumer step, outside all locks."""
    now = 0
    hook = None

    def clock(self):
        return self.now

    def pop_due(self, at):
        row = super().pop_due(at)
        if row is not None:
            self.now += 1
            if self.status()["accepted"] < 96:
                if self.hook:
                    self.hook()
                self.extra()
            else:
                self.close()
        return row

    def extra(self):
        self.probe.post("case", self.status()["accepted"] + 1, "21", timeout=0)

    def pause(self, active, deadline):
        if not self.due(self.now) and deadline is not None:
            self.now = max(self.now, deadline)


def stress(interrupt):
    notes, data, invoked = [], {"a": WORK}, []

    def get(key):
        if box.now > 20 and not invoked:
            invoked.append(box.now)
            if interrupt == "in_gate":
                owner.work(3, "暂停事项提醒")
            if interrupt == "revoked":
                data["a"] = replace(WORK, push=False)
        return data[key]

    box = Traffic("u", {"rack": get}, capacity=28, reserve=3)
    box.probe = Source(box, "probe")
    owner = MeterOwner(box)
    app = MeterSession(box, {"h": MeterSpec("热床", "余量", "支", 60, 5,
                                              18 if interrupt == "expired" else 1000)},
                       receiver=lambda m: notes.append(m) is None, capture=True,
                       urgent_on_ready=True, track_mail=True, work="local", merge_ms=0)
    meter = app.open("h")
    meter.post(1, 0, 4)
    port = box.tasks("rack")
    port.notify("a")
    while box.status()["accepted"] < 16:
        box.extra()

    def change():
        if box.now == 22:
            if interrupt == "pause":
                owner.post(1, "/停")
            elif interrupt == "normal":
                meter.post(2, box.now, 31)
            elif interrupt == "reassign":
                data["a"] = replace(WORK, revision=2, assignee="other")
                port.notify("a")
    box.hook = change
    report = app.run(None, max_calls=0)
    if report != replay.verify(*replay.snapshot(app)):
        raise AssertionError("capture and replay differ")
    return [n for n in notes if n.kind == "push"], report


class TrafficTests(unittest.TestCase):
    def test_independent_pushes_progress_while_supply_continues(self):
        rows, report = stress(None)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(16 <= n.admitted < 70 for n in rows))
        self.assertIn(TEXT, rows[0].text)
        self.assertEqual(report["received"], 96)

    def test_new_command_newer_value_reassignment_access_change_or_expiry(self):
        for op, action, alert in [("pause", 0, 0), ("normal", 1, 0), ("reassign", 0, 1),
                                  ("expired", 1, 0), ("revoked", 0, 1), ("in_gate", 0, 1)]:
            with self.subTest(op=op):
                rows, report = stress(op)
                self.assertEqual(sum(TEXT in n.text for n in rows), action)
                self.assertEqual(sum("热床" in n.text for n in rows), alert)
                self.assertEqual(report["calls"], 0)
