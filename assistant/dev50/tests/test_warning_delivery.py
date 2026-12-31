"""The receiving end of an optional owner-defined alert. No network or model."""
from copy import deepcopy
import unittest

from eventlab import replay
from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.ingress import LiveInbox
from eventlab.session import Source


SPECS = {"bin": MeterSpec("辅料区", "存量", "袋", 60, 5, 25),
         "peer": MeterSpec("工位", "余量", "张", 100, 4, 100)}
RANGES = {"bin": (8, 36)}
SET, SHOW, CLEAR = "辅料区存量低于20袋时提醒我", "查看辅料区的预警", "撤销辅料区的预警"


class Clock(LiveInbox):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.actions and (deadline is None or self.actions[0][0] <= deadline):
            self.now, action = self.actions.pop(0)
            action()
        elif deadline is not None:
            self.now = max(self.now, deadline)
        else:
            self.close()


class Desk:
    def __init__(self, gate=None, *, ranges=RANGES, accept=True, merge=4):
        self.box = Clock()
        self.notes = []
        self.app = MeterSession(self.box, SPECS, warning_ranges=ranges, warning_gate=gate,
                                receiver=lambda n: self.notes.append(n) is None and accept,
                                merge_ms=merge, capture=True, on_chat_limit="report")
        self.port = self.app.open("bin")
        self.owner = MeterOwner(self.box)
        self.box.actions = []

    def run(self, *actions):
        def step(i, value):
            if type(value) is str:
                self.owner.post(i, value)
            elif callable(value):
                value()
            else:
                self.port.post(i, self.box.now, value)
        self.box.actions = [(at, lambda i=i, v=v: step(i, v)) for i, (at, v) in enumerate(actions, 1)]
        summary = self.app.run(None, max_calls=0)
        self.record = replay.snapshot(self.app)
        if summary != replay.verify(*self.record):
            raise AssertionError("replay differs")
        return [n.text for n in self.notes if n.kind == "push"]


class PersonalWarnings(unittest.TestCase):
    def test_exact_threshold_then_original_then_rearm_then_withdraw(self):
        d = Desk()
        rows = d.run((1, SET), (3, SHOW), (5, 20), (10, 19), (12, 17), (20, 14),
                     (30, 5), (36, 6), (40, 23), (50, 18), (60, CLEAR), (61, SHOW),
                     (65, 32), (70, 15), (77, 4))
        self.assertEqual(len(rows), 4)
        for row, part in zip(rows, ("17 袋", "偏低，当前为5袋", "18 袋", "偏低，当前为4袋")):
            self.assertIn(part, row)
        self.assertEqual([n.at for n in d.notes if n.kind == "push"], [14, 34, 54, 81])
        controls = [n for n in d.notes if n.kind == "control"]
        self.assertIn("19 袋", controls[1].text)
        self.assertIn("未设置", controls[-1].text)
        self.assertEqual([n.origin[1] for n in controls], [1, 2, 11, 12])

    def test_explicit_grant_only_and_no_implicit_conversion(self):
        for ranges in ({}, RANGES):
            d = Desk(ranges=ranges)
            rows = d.run((1, "把辅料区的预警改成5袋"), (2, "预警 bin <= 37 袋"),
                         (3, "工位低于18张就提醒我"), (4, "辅料区低于10千克提醒我"),
                         (5, "如果辅料区低于18袋就提醒我"), (7, 9), (20, 4))
            self.assertEqual(len(rows), 1)
            self.assertIn("偏低", rows[0])
            self.assertTrue(all("未变" in n.text for n in d.notes if n.kind == "control"))
            self.assertEqual(d.app.summary()["calls"], 0)
        with self.assertRaises(ValueError):
            Desk(ranges={"bin": (5, 50)})
        for bad in ({"zzz": (10, 20)}, {"bin": [10, 61]}, {"bin": (True, 30)}):
            with self.assertRaises(ValueError):
                Desk(ranges=bad)

    def test_external_text_is_never_authority(self):
        d = Desk()
        msg = Source(d.box, "group")
        rows = d.run((1, lambda: msg.post("work", 1, SET)), (3, SHOW), (6, 15))
        self.assertNotIn("bin", d.app._warnings.limits)
        self.assertTrue(any("未设置" in n.text for n in d.notes))
        self.assertFalse(any("个人预警" in t for t in rows))

    def test_mute_read_and_reconnect(self):
        d = Desk()
        def reconnect():
            d.port = d.app.open("bin")
        pushes = d.run((1, SET), (5, 16), (7, "关闭设备关注"), (11, "恢复设备关注"),
                       (15, 14), (18, SET), (20, 13), (28, 25), (30, 12),
                       (31, "查设备 辅料区"), (37, 11), (42, reconnect), (43, 10),
                       (51, 30), (52, "/停"), (53, 12), (54, "/开"), (56, 13))
        self.assertEqual(len(pushes), 1)
        self.assertIn("10 袋", pushes[0])
        self.assertTrue(any(n.kind == "answer" and "12袋" in n.text for n in d.notes))

    def test_conflict_and_newer_normal_or_lower_sample_beat_pending(self):
        d = Desk()
        pushes = d.run((1, SET), (2, 14), (3, lambda: d.port.post(2, 2, 15)),
                       (9, 16), (10, 24), (19, 10), (20, 4))
        self.assertEqual(len(pushes), 1)
        self.assertIn("偏低", pushes[0])

    def test_denial_observed_at_delivery_does_not_disable_original_alarm(self):
        calls = []
        def gate(alias, op, value, reading):
            calls.append((op, value, reading.seq if reading else None))
            if op == "show":
                raise LookupError
            return True if op == "set" else 1  # Fail closed on truthy non-bool.
        d = Desk(gate)
        rows = d.run((1, SET), (2, SHOW), (3, 18), (13, 15), (20, 4), (27, CLEAR))
        self.assertEqual(calls, [("set", 19, None), ("show", 19, None), ("push", 19, 3)])
        self.assertEqual(len(rows), 1)
        self.assertIn("偏低", rows[0])
        self.assertIn("已撤销", d.notes[-1].text)
        events, info = deepcopy(d.record)
        info["meters"]["warning_checks"][-1][-1] = True
        with self.assertRaises(ValueError):
            replay.verify(events, info)

    def test_gate_races_a_new_command_or_stale_sample(self):
        for mode in ("expired", "clear", "superseded"):
            def gate(alias, op, value, reading):
                if op == "push":
                    if mode == "expired":
                        d.box.now += 25
                    elif mode == "clear":
                        d.owner.post(40, CLEAR)
                    else:
                        d.port.post(12, d.box.now, 54)
                return True
            d = Desk(gate)
            self.assertEqual(d.run((1, SET), (3, 12)), [])
