"""Bounded crossed loads, corrections, receipt timing and device-specific attention."""
from collections import deque
from dataclasses import asdict
import unittest

from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.ingress import LiveInbox
from eventlab.owner import OwnerInput
from eventlab.session import Source


class Timeline(LiveInbox):
    """Only the clock and wait are synthetic. All offers use their real ports."""
    def __init__(self, case, specs, *, merge_ms=30, receiver=None, **options):
        super().__init__(**options)
        self.now = 0
        self.end = case["end_ms"]
        self.remaining = deque(case["events"])
        self.ports = {}
        self.offers = []
        self.echo_delays = deque()
        self.owner = MeterOwner(self)
        self.written = []
        self.sent = []
        self.receiver = receiver
        self.session = MeterSession(self, specs, receiver=self.receive, merge_ms=merge_ms, capture=True)

    def clock(self):
        return self.now

    def advance(self, to):
        if to < self.now:
            raise ValueError("clock rollback")
        while self.remaining and self.remaining[0][0] <= to:
            row = self.remaining.popleft()
            self.now, operation, *args = row
            try:
                if operation == "open":
                    alias, gen = args
                    port = self.session.open(alias, timeout=0)
                    if port._generation != gen:
                        raise AssertionError("fixture skipped a generation")
                    self.ports[alias, gen] = port
                elif operation in ("sample", "close"):
                    alias, gen, *payload = args
                    port = self.ports[alias, gen]
                    if operation == "close":
                        port.close(timeout=0)
                    else:
                        port.post(*payload, timeout=0)
                elif operation in ("ask", "set"):
                    event = self.owner.post(len(self.offers)+1, args[0], timeout=0)
                    if event.source == "chat":
                        self.echo_delays.append(args[1] if len(args) > 1 else 0)
                elif operation == "source":
                    name, key, seq, value = args
                    Source(self, name).post(key, seq, value, timeout=0)
                else:
                    raise ValueError("unknown input")
            except ValueError as exc:
                self.offers.append([row, "rejected", str(exc)])
            else:
                self.offers.append([row, "queued"])
        self.now = to
        if to >= self.end and not self.remaining:
            self.close()

    def pause(self, active, deadline):
        if active:
            raise AssertionError("No provider calls in this experiment")
        if self.due(self.now):
            return
        target = self.remaining[0][0] if self.remaining else max(self.now, self.end)
        if deadline is not None:
            target = min(target, deadline) if self.live() else deadline
        self.advance(max(self.now, target))

    def receive(self, note):
        rid = "w" + str(len(self.sent)+1)
        self.sent.append([rid, self.clock(), asdict(note)])
        if note.kind == "chat":
            self.advance(self.now + self.echo_delays.popleft())
        if self.receiver and self.receiver(self, note) is not True:
            return False
        self.written.append([rid, self.clock(), asdict(note)])
        return True

    def run_session(self):
        self.advance(0)
        return self.session.run(None, max_calls=0)


SPEC = {"a": MeterSpec("墨盒", "剩余墨量", "毫升", 90, 5, 500),
        "b": MeterSpec("标签卷", "剩余张数", "张", 120, 5, 500)}
OPEN = [[0, "open", "a", 1], [0, "open", "b", 1]]
LOW = [10, "sample", "a", 1, 1, 10, 4]
QUESTION = "墨盒现在还剩多少？"


def trial(*rows, merge=30, end=800, receiver=None, cls=Timeline):
    line = cls({"events": OPEN + list(rows), "end_ms": end}, SPEC,
               merge_ms=merge, receiver=receiver)
    result = line.run_session()
    assert result["calls"] == 0 and line.status()["complete"]
    assert not line.remaining and line.now >= end
    return line


def actual(line, kind):
    return [(at, m["text"]) for _, at, m in line.written if m["kind"] == kind]


class Tests(unittest.TestCase):
    def test_reconnect_does_not_lose_an_undelivered_low(self):
        again = ([14, "close", "a", 1], [15, "open", "a", 2],
                 [16, "sample", "a", 2, 1, 16, 2])
        self.assertEqual(actual(trial(LOW, *again), "push"),
                         [(46, "墨盒，剩余墨量偏低，当前为2毫升，采样于 16 ms。")])
        self.assertEqual(actual(trial(LOW, [12, "ask", QUESTION], *again), "push"), [])
        for disable, enable in (("/停", "/开"), ("关闭设备关注", "恢复设备关注"),
                                ("只关注设备 标签卷", "改为关注设备 墨盒")):
            with self.subTest(disable=disable):
                line = trial(LOW, [12, "set", disable], [13, "set", enable], *again)
                self.assertEqual(actual(line, "push"), [])

    def test_low_expires_while_reading_and_can_be_refreshed(self):
        def slow(box, note):
            if note.kind == "answer" and note.at == 499:
                box.advance(500)
            return True
        line = trial([495, "sample", "a", 1, 1, 0, 4],
                     [499, "ask", "查看设备关注"], [499, "ask", QUESTION],
                     [501, "sample", "a", 1, 2, 501, 2], receiver=slow)
        self.assertIn("未知", actual(line, "answer")[-1][1])
        self.assertEqual(actual(line, "push"),
                         [(531, "墨盒，剩余墨量偏低，当前为2毫升，采样于 501 ms。")])

    def test_conflicted_low_requires_a_new_confirmed_reading(self):
        conflict = [11, "sample", "a", 1, 1, 10, 40]
        line = trial(LOW, conflict, [60, "sample", "a", 1, 2, 60, 2])
        self.assertEqual([t for t, _ in actual(line, "push")], [90])
        line = trial(LOW, conflict, [60, "sample", "a", 1, 2, 60, 20])
        self.assertFalse(actual(line, "push"))

    def test_same_input_immediate_vs_hold(self):
        for at in (20, 40):
            with self.subTest(ask_at=at):
                rows = (LOW, [at, "ask", QUESTION])
                fast = trial(*rows, merge=0)
                hold = trial(*rows)
                self.assertEqual(len(actual(fast, "push")), 1)
                self.assertFalse(actual(hold, "push"))
                self.assertEqual(actual(hold, "answer"), actual(fast, "answer"))
                self.assertEqual(actual(hold, "answer"), [(at, "墨盒，剩余墨量偏低，当前为4毫升，采样于 10 ms。")])

    def test_correction_before_alarm_and_aba(self):
        rows = (LOW, [18, "sample", "a", 1, 2, 18, 40],
                [27, "sample", "a", 1, 3, 27, 4])
        self.assertEqual([t for t, _ in actual(trial(*rows, merge=0), "push")], [10, 27])
        self.assertEqual([t for t, _ in actual(trial(*rows), "push")], [57])
        for cancel in ([20, "sample", "a", 1, 2, 20, 50], [20, "close", "a", 1],
                       [20, "open", "a", 2], [20, "sample", "a", 1, 1, 10, 20]):
            with self.subTest(cancel=cancel):
                self.assertFalse(actual(trial(LOW, cancel), "push"))

    def test_merged_latest_once_and_not_later(self):
        rows = [LOW] + [[i, "sample", "a", 1, i, i, 2] for i in range(11, 200)]
        line = trial(*rows)
        self.assertEqual(actual(line, "push"), [(40, "墨盒，剩余墨量偏低，当前为2毫升，采样于 40 ms。")])
        self.assertEqual(len(line.session.events), 192)

    def test_disjoint_devices_and_covered_alarm(self):
        line = trial(LOW, [10, "sample", "b", 1, 1, 10, 4], [20, "ask", QUESTION],
                     [60, "ask", "标签卷现在还剩多少？"])
        self.assertEqual(actual(line, "push"), [(40, "标签卷，剩余张数偏低，当前为4张，采样于 10 ms。")])
        self.assertIn("毫升", actual(line, "answer")[0][1])
        self.assertIn("张", actual(line, "answer")[1][1])

    def test_early_sample_is_not_arrival(self):
        rows = ([495, "sample", "a", 1, 1, 0, 1], [500, "ask", QUESTION])
        direct, line = trial(*rows, merge=0), trial(*rows)
        self.assertEqual(actual(direct, "push"), [(495, "墨盒，剩余墨量偏低，当前为1毫升，采样于 0 ms。")])
        self.assertEqual(actual(direct, "answer"), actual(line, "answer"))
        self.assertEqual(actual(line, "push"), [(499, "墨盒，剩余墨量偏低，当前为1毫升，采样于 0 ms。")])
        self.assertEqual(actual(line, "answer"), [(500, "墨盒，当前读数未知。")])

    def test_commit_expires_after_preparation(self):
        class CrossExpiry(Timeline):
            def read_boundary(self):
                if self.session.reads and self.now == 509:
                    self.advance(510)
                return super().read_boundary()
        line = trial([10, "sample", "a", 1, 1, 10, 32], [509, "ask", QUESTION], cls=CrossExpiry)
        self.assertEqual(actual(line, "answer"), [(510, "墨盒，当前读数未知。")])

    def test_ninth_queued_update_older_than_now(self):
        # The question echo blocks through ms 40. The 9th event of this
        # dispatch group is stamped 29 and must not become stale at preparation.
        line = trial([10, "sample", "a", 1, 1, 10, 20], [20, "ask", QUESTION, 20],
                     *[[t, "sample", "b", 1, t, t, 20] for t in range(21, 28)],
                     [29, "sample", "a", 1, 2, 29, 8])
        self.assertEqual(actual(line, "answer"), [(40, "墨盒，剩余墨量为8毫升，采样于 29 ms。")])

    def test_pending_update_during_first_receiver(self):
        def delay(box, note):
            if note.kind == "push":
                box.advance(42)
            return True
        line = trial(LOW, [10, "sample", "b", 1, 1, 10, 1], [41, "close", "b", 1], receiver=delay)
        self.assertEqual([at for _, at, _ in line.sent], [40])
        self.assertEqual([at for _, at, _ in line.written], [42])
        self.assertIn("墨盒", actual(line, "push")[0][1])

    def test_switch_close_restore_and_global_scope(self):
        line = trial([1, "set", "只关注设备 墨盒"], LOW, [15, "set", "改为关注设备 标签卷"],
                     [16, "set", "改为关注设备 错名"], [18, "ask", "查看设备关注"],
                     [20, "sample", "b", 1, 1, 20, 3], [60, "set", "关闭设备关注"],
                     [70, "sample", "b", 1, 2, 70, 30], [75, "sample", "b", 1, 3, 75, 3],
                     [77, "ask", QUESTION], [80, "set", "恢复设备关注"],
                     [90, "sample", "b", 1, 4, 90, 2], [100, "set", "/停"],
                     [110, "set", "只关注设备 墨盒"], [115, "ask", "查看设备关注"],
                     [120, "sample", "a", 1, 2, 120, 21], [130, "sample", "a", 1, 3, 130, 4],
                     [140, "set", "/开"], [150, "sample", "a", 1, 4, 150, 21],
                     [160, "sample", "a", 1, 5, 160, 4])
        self.assertEqual([t for t, _ in actual(line, "push")], [50, 190])
        self.assertIn("标签卷", actual(line, "answer")[0][1])
        self.assertIn("4毫升", actual(line, "answer")[1][1])
        self.assertIn("不允许", actual(line, "answer")[2][1])

    def test_mute_and_resume_does_not_reissue(self):
        for stop, start in (("/停", "/开"), ("关闭设备关注", "恢复设备关注")):
            with self.subTest(stop=stop):
                self.assertFalse(actual(trial(LOW, [15, "set", stop], [16, "set", start],
                                              [20, "sample", "a", 1, 2, 20, 1]), "push"))
        line = trial([0, "set", "/停"], [1, "set", "接下来1秒只提醒设备异常"],
                     [990, "sample", "a", 1, 1, 990, 1], [1002, "set", "/开"], end=1300)
        self.assertFalse(actual(line, "push"))

    def test_explicit_receiver_failure(self):
        line = Timeline({"end_ms": 800, "events": OPEN+[LOW, [20, "ask", QUESTION]]}, SPEC,
                        receiver=lambda _, note: note.kind != "answer")
        with self.assertRaises(OSError):
            line.run_session()
        self.assertEqual([n["kind"] for _, _, n in line.sent], ["chat", "answer"])
        self.assertFalse(actual(line, "answer"))
        self.assertIn("a", line.session._due)

    def test_foreign_source_cannot_change_watch_or_route(self):
        line = trial([5, "source", "inbox", "a", 1, "关闭设备关注"], LOW,
                     [15, "sample", "a", 1, 2, 15, "/停"], [20, "ask", "查看设备关注"])
        self.assertEqual(len(actual(line, "push")), 1)
        self.assertIn("全部", actual(line, "answer")[0][1])
        self.assertEqual(line.offers[4][1], "rejected")
        for source in ("control", "chat", "device"):
            with self.assertRaises(ValueError):
                Source(line, source)

    def test_reserved_slot_and_invalid_payload(self):
        box = LiveInbox(capacity=3, reserve=1)
        dev = MeterSession(box, SPEC)
        with self.assertRaises(ValueError):
            dev.open("z")
        port = dev.open("a")
        for args in ((True, 0, 1), (1, 0, False), (1, 0, 91), (1, 0, "关闭设备关注")):
            with self.assertRaises(ValueError):
                port.post(*args, timeout=0)
        port.post(1, box.clock(), 30, timeout=0)
        with self.assertRaises(TimeoutError):
            port.post(2, box.clock(), 31, timeout=0)
        self.assertEqual(MeterOwner(box).post(1, QUESTION, timeout=0).source, "chat")
        self.assertEqual(box.status()["accepted"], 3)
        box.close()

    def test_native_source_and_receipts_with_real_clock(self):
        written = []
        box = LiveInbox()
        session = MeterSession(box, {"x": MeterSpec("水箱", "剩余水量", "升", 150, 5, 60000)},
                               receiver=lambda n: written.append(n) is None, capture=True)
        port = session.open("x")
        port.post(1, box.clock(), 12)
        OwnerInput(box).post(1, "水箱现在还剩多少？")
        box.close()
        result = session.run(None, max_calls=0)
        self.assertEqual((result["calls"], result["received"], result["answers"]), (0, 3, 1))
        self.assertIn("12升", written[-1].text)
        self.assertEqual([e["source"] for e in session.events], ["device", "device", "chat"])

    def test_old_probe_inbox_and_device_do_not_share_a_card(self):
        line = trial(LOW, [11, "source", "inbox", "a", 1, "@我 请核对库存"],
                     [12, "source", "organizer", "gate", 1, "东门"],
                     *[[t, "source", "probe", "case", t, "33"] for t in range(20, 341, 40)])
        pushes = [text for _, text in actual(line, "push")]
        self.assertEqual(len(pushes), 4)
        for expected in ("东门", "库存", "毫升", "样品箱"):
            self.assertEqual(sum(expected in p for p in pushes), 1)
        self.assertEqual(set(line.session.state.cards), {"gate", "case", "a"})

    def test_duplicate_name_rejected(self):
        with self.assertRaises(ValueError):
            MeterSession(LiveInbox(), {"x": SPEC["a"], "y": SPEC["a"]})

    def test_generic_device_query_and_unknown_while_closed(self):
        line = trial([1, "ask", "查设备 墨盒"], LOW, [12, "ask", "查设备 墨盒"],
                     [14, "close", "a", 1], [16, "ask", "查设备 墨盒"])
        self.assertEqual(actual(line, "answer"), [
            (1, "墨盒，当前读数未知。"), (12, "墨盒，剩余墨量偏低，当前为4毫升，采样于 10 ms。"),
            (16, "墨盒，当前读数未知。")])
        self.assertFalse(actual(line, "push"))


if __name__ == "__main__":
    unittest.main()
