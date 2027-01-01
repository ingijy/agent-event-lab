"""Deterministic receipt tests. The clock controls only when real ports are used."""
from copy import deepcopy
import unittest

from eventlab import replay
from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.ingress import LiveInbox


class Clock(LiveInbox):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if active:
            raise AssertionError("no provider")
        if self.due(self.now):
            return
        if self.steps and (deadline is None or self.steps[0][0] <= deadline):
            self.now, action = self.steps.pop(0)
            self.submit(action)
        elif deadline is None:
            self.close()
        else:
            self.now = max(deadline, self.now)


class Rig:
    def __init__(self, *, ttl=100, enabled=True, **options):
        self.box = Clock()
        self.box.submit = self.submit
        self.notes = []
        self.owner = MeterOwner(self.box)
        self.turn = self.seq = 0
        specs = {"bin": MeterSpec("辅料区", "存量", "袋", 60, 10, ttl),
                 "peer": MeterSpec("料斗", "余量", "升", 80, 10, 100)}
        if enabled:
            options.setdefault("urgent_low", ("bin",))
        self.app = MeterSession(self.box, specs, capture=True, receiver=self.receive, **options)
        self.reconnect()

    def receive(self, message):
        self.notes.append(message)
        return True

    def reconnect(self):
        self.port = self.app.open("bin")
        self.seq = 0

    def submit(self, item):
        if callable(item):
            item()
        elif isinstance(item, str):
            self.turn += 1
            self.owner.post(self.turn, item)
        else:
            self.seq += 1
            self.port.post(self.seq, self.box.now, item)

    def queued(self, *steps):
        # A busy consumer sees all these already admitted inputs together.
        def burst():
            for t, item in steps:
                self.box.now = t
                self.submit(item)
        return steps[0][0], burst

    def run(self, *steps):
        self.box.steps = list(steps)
        result = self.app.run(None, max_calls=0)
        self.capture = replay.snapshot(self.app)
        if replay.verify(*self.capture) != result or result["calls"] or self.box.steps:
            raise AssertionError("incomplete delivery or replay mismatch")
        return [(m.at, m.text) for m in self.notes if m.kind == "push"]


class UrgentLowTests(unittest.TestCase):
    def test_separate_arrivals_and_default(self):
        trace = ((0, 18), (10, 9), (25, 7))
        old = Rig(enabled=False)
        self.assertEqual(old.run(*trace), [(40, "辅料区，存量偏低，当前为7袋，采样于 25 ms。")])
        self.assertNotIn("urgent_low", old.capture[1]["meters"])
        fast = Rig()
        self.assertEqual(fast.run(*trace), [(10, "辅料区，存量偏低，当前为9袋，采样于 10 ms。")])
        events, info = deepcopy(fast.capture)
        self.assertEqual(info["meters"]["urgent_low"], ["bin"])
        info["meters"]["urgent_low"] = ["peer"]
        with self.assertRaises(ValueError):
            replay.verify(events, info)

    def test_already_queued_latest_with_fresh_first_and_no_repeat(self):
        d = Rig()
        rows = d.run((0, 18), d.queued((10, 9), (25, 7)), (26, 5))
        self.assertEqual(rows, [(25, "辅料区，存量偏低，当前为7袋，采样于 25 ms。本段首个低值为9袋，采样于 10 ms。")])

    def test_active_read_covers_the_episode(self):
        d = Rig()
        self.assertFalse(d.run((0, 18), d.queued((10, 9), (25, 7), (26, "查设备 辅料区")), (27, 6)))
        answer, = [m.text for m in d.notes if m.kind == "answer"]
        self.assertIn("当前为7袋，采样于 25 ms", answer)
        self.assertIn("首个低值为9袋，采样于 10 ms", answer)

    def test_first_and_current_have_independent_expiry(self):
        for now, expected in ((35, [(35, "辅料区，存量偏低，当前为7袋，采样于 25 ms。")]), (50, [])):
            with self.subTest(now=now):
                d = Rig(ttl=25)
                rows = d.run((0, 18), d.queued((10, 9), (25, 7), (now, lambda: None)))
                self.assertEqual(rows, expected)

    def test_queued_recovery_or_disconnect_and_intervening_revocation(self):
        for op in ("recover", "close", "global", "watch", "conflict"):
            with self.subTest(op=op):
                d = Rig()
                endings = {
                    "recover": [(28, 18)],
                    "close": [(28, d.port.close)],
                    "global": [(28, "/停"), (29, "/开"), (30, 6)],
                    "watch": [(28, "关闭设备关注"), (29, "恢复设备关注"), (30, 6)],
                    "conflict": [(28, lambda: d.port.post(3, 25, 8))],
                }
                self.assertFalse(d.run((0, 18), d.queued((10, 9), (25, 7), *endings[op])))

    def test_prior_evidence_lost_on_conflicting_old_retry(self):
        d = Rig()
        rows = d.run((0, 18), d.queued((10, 9), (25, 7), (28, lambda: d.port.post(2, 10, 11))))
        self.assertEqual(rows, [(28, "辅料区，存量偏低，当前为7袋，采样于 25 ms。")])

    def test_reconnect_before_and_after_receipt(self):
        d = Rig()
        rows = d.run((0, 18), d.queued((10, 9), (11, d.port.close), (12, d.reconnect), (13, 7)))
        self.assertEqual(rows, [(13, "辅料区，存量偏低，当前为7袋，采样于 13 ms。")])
        d = Rig()
        rows = d.run((0, 18), (10, 9), (11, d.port.close), (12, d.reconnect), (13, 7),
                     (14, 11), (15, 10), (16, 8))
        self.assertEqual([at for at, _ in rows], [10, 15])
        self.assertIn("当前为10袋", rows[-1][1])
        self.assertNotIn("9袋", rows[-1][1])

    def test_peer_and_personal_warning_still_merge(self):
        d = Rig(warning_ranges={"bin": (11, 36)})
        peer = d.app.open("peer")
        rows = d.run((1, "辅料区存量低于20袋时提醒我"), (3, 25),
                     d.queued((10, 18), (10, lambda: peer.post(1, 10, 9))),
                     d.queued((25, 16), (25, lambda: peer.post(2, 25, 7))),
                     (60, 9), (75, 7))
        self.assertEqual([at for at, _ in rows], [40, 40, 60])
        self.assertIn("当前为7升", rows[0][1])
        self.assertIn("个人预警", rows[1][1])
        self.assertIn("16 袋", rows[1][1])
        self.assertIn("当前为9袋", rows[2][1])

    def test_low_beats_pending_personal_warning(self):
        d = Rig(warning_ranges={"bin": (11, 36)})
        rows = d.run((1, "辅料区存量低于20袋时提醒我"), (3, 18), (10, 9), (25, 7))
        self.assertEqual([at for at, _ in rows], [10])
        self.assertIn("当前为9袋", rows[0][1])

    def test_recovery_after_eight_event_prefix(self):
        d = Rig()
        peer = d.app.open("peer")
        others = [(i, lambda i=i: peer.post(i, i, 17)) for i in range(11, 28)]
        self.assertFalse(d.run((0, 18), d.queued((10, 9), *others, (28, 18))))

    def test_each_push_rechecks_input_after_another_receipt(self):
        class Interleaved(Rig):
            def receive(self, message):
                if message.kind == "push" and message.text.startswith("料斗"):
                    self.box.now += 1
                    self.submit(18)
                return super().receive(message)

        d = Interleaved(urgent_low=["bin", "peer"])
        peer = d.app.open("peer")
        # Same due time. During the peer's write, the bin has already recovered.
        rows = d.run((0, 18), d.queued((10, lambda: peer.post(1, 10, 5)), (10, 9)))
        self.assertEqual(len(rows), 1)
        self.assertIn("料斗", rows[0][1])

    def test_bad_host_options(self):
        for value in ("bin", True, ("missing",), ("bin", "bin"), [None]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Rig(urgent_low=value)
