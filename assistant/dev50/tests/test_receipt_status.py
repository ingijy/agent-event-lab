"""Visibility at the receiver, not the raw source or the pending queue."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from queue import Queue
import unittest

from eventlab.hub import EventHub, Feed, Watch
from eventlab.topics import FocusOwner, FocusSession


class StateWrites(unittest.TestCase):
    def setup_session(self, *, watch=True, enabled=True, deny=None, route="notify", readings=()):
        self.rows = {}
        self.grants = {"read", "status", "push", "invalidate"}
        self.gates = []
        self.inside = []
        self.seen = []
        self.route = route
        self.queue = Queue()

        def permit(who, key, version, use):
            return (who == "me" and self.rows[key]["version"] == version and use in self.grants)

        @contextmanager
        def gate(access):
            self.gates.append(access)
            self.inside.append(access)
            try:
                yield ((not deny or not deny(self, access)) and
                       all(permit(access.person, access.key, access.version, p) for p in access.purposes))
            finally:
                self.inside.pop()

        def receive(note):
            self.seen.append((note, tuple(self.inside)))
            if note.kind != "chat":
                self.queue.put(note)
            return True

        self.box = EventHub("me", {"stream": Feed(self.rows.get, permit)},
                            watches={"stream": Watch("<", 8, "余量（米）")} if watch else {})
        self.port = self.box.port("stream")
        self.owner = FocusOwner(self.box)
        self.app = FocusSession(self.box, window=12, receiver=receive, topic_gate=gate,
                                status_sources={"stream"} if enabled else (), readings=readings)
        self.pool = ThreadPoolExecutor(1)
        self.addCleanup(self.pool.shutdown)
        self.running = self.pool.submit(self.app.run, None, max_calls=0)
        self.addCleanup(self.running.result, timeout=4)
        self.addCleanup(self.box.close)

    def update(self, n, **row):
        self.rows["unit"] = dict(version=n, **row)
        if self.route == "refresh":
            self.port.refresh(["unit"])
        else:
            self.port.notify("unit")

    def wait(self):
        return self.queue.get(timeout=3)

    def test_registered_target_visible_on_detail_only(self):
        for mode in ("notify", "refresh"):
            with self.subTest(mode=mode):
                self.setup_session(route=mode, readings=(("stream","side-a","南廊线盘"),
                                                        ("stream","unit","北廊线盘")))
                self.rows["side-a"] = dict(version=1, value=28)
                self.port.notify("side-a")
                self.update(1,value=7)
                first = self.wait()
                self.owner.submit(1,"R1")
                again = self.wait()
                self.update(2,value=24)
                end = self.wait()
                for receipt in (first, again, end):
                    self.assertIn("M2 北廊线盘", receipt.text)
                    self.assertNotIn("南廊", receipt.text)
                    self.assertNotIn("unit", receipt.text)
                self.assertIn("R1 已解除",end.text)
                self.grants.remove("status")
                self.update(3,value=5)
                self.assertNotIn("北廊", self.wait().text)

    def test_first_value_and_read_are_different_snapshots_of_one_incident(self):
        self.setup_session()
        self.update(1, value=6)
        first = self.wait()
        self.assertEqual(first.reference, "R1")
        self.assertIn("当前读数 6", first.text)
        self.assertEqual(self.seen[-1][1][0].purposes, {"read", "push", "status"})
        self.update(2, value=5.5)
        self.owner.submit(1, "R1")
        again = self.wait()
        self.assertEqual((again.kind, again.reference), ("answer", "R1"))
        self.assertIn("当前读数 5.5", again.text)
        self.assertEqual(self.seen[-1][1][0].version, 2)
        self.assertEqual(self.seen[-1][1][0].purposes, {"read", "status"})
        self.update(3, value=8)
        recovery = self.wait()
        self.assertIn("R1 已解除", recovery.text)
        self.assertIn("当前读数 8", recovery.text)
        self.assertEqual(self.seen[-1][1][0].purposes, self.grants)
        self.update(4, value=7)
        self.assertEqual(self.wait().reference, "R2")

    def test_opt_in_and_permission_are_separate(self):
        self.setup_session(enabled=False)
        self.update(1, value=7)
        self.assertNotIn("当前读数", self.wait().text)
        self.update(2, value=9)
        self.assertNotIn("已解除", self.wait().text)
        self.assertEqual(self.gates, [])

    def test_no_status_right_does_not_withhold_a_granted_invalidation(self):
        self.setup_session(route="refresh")
        self.grants.remove("status")
        self.update(1, value=3)
        self.assertNotIn("读数", self.wait().text)
        self.grants = {"invalidate"}
        self.update(2, value=19)
        result = self.wait()
        self.assertIn("已失效", result.text)
        self.assertNotIn("19", result.text)
        self.assertEqual(self.gates[-1].purposes, {"invalidate"})

    def test_host_can_decline_detail_and_allow_only_an_ordinary_receipt(self):
        self.setup_session(deny=lambda app, access: "status" in access.purposes)
        self.update(1, value=4)
        self.assertNotIn("当前读数", self.wait().text)
        self.update(2, value=21)
        self.assertIn("已失效", self.wait().text)
        self.assertEqual([a.purposes for a in self.gates], [
            {"read", "status", "push"}, {"push"}, {"read", "push", "status", "invalidate"}, {"invalidate"}])

    def test_change_between_resolve_and_host_gate_prevents_even_fallback(self):
        def supersede(app, access):
            if access.version == 1:
                app.rows["unit"] = dict(version=2, value=14)
                return True
            return False
        self.setup_session(deny=supersede)
        self.update(1, value=5)
        self.box.close()
        report = self.running.result(4)
        self.assertEqual(report["alerts"], 0)
        self.assertEqual(self.seen, [])
        self.assertFalse(self.app.state.changes.shown)

    def test_reassignment_does_not_reveal_another_persons_outcome(self):
        self.setup_session(watch=False)
        self.update(1, text="校准刻度", participants=["me"])
        self.wait()
        self.update(2, text="处理新工单", participants=["other"], state="done")
        minimal = self.wait().text
        self.assertIn("不再适用", minimal)
        self.assertNotIn("新工单", minimal)
        self.assertNotIn("已完成", minimal)

    def test_cancelled_work_is_not_a_sensor_recovery(self):
        self.setup_session(watch=False)
        self.update(1, text="重新配平", participants=["me"])
        self.wait()
        self.update(2, text="不要泄露的理由", participants=["me"], state="cancelled")
        output = self.wait().text
        self.assertIn("R1", output)
        self.assertIn("已撤销", output)
        self.assertNotIn("理由", output)
        self.assertNotIn("解除", output)

    def test_invalid_sources(self):
        box = EventHub("me", {"known": Feed({}.get, lambda *a:False)})
        with self.assertRaises(ValueError):
            FocusSession(box, status_sources={"missing"})
        with self.assertRaises(TypeError):
            FocusSession(box, status_sources="known")
        box.close()
