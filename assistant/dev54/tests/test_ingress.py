"""No knowledge of the later source is available when the consumer falls asleep."""
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from eventlab.dialogue import DialogueEngine
from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.scoring import measure, savings


class Watched(DialogueEngine):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.read_committed = threading.Event()

    def commit_reads(self, *args):
        super().commit_reads(*args)
        self.read_committed.set()


class LiveInputTests(unittest.TestCase):
    def test_wakes_while_all_model_slots_are_occupied_and_rechecks_pause(self):
        for slots in (1, 2):
            with self.subTest(slots=slots), ThreadPoolExecutor(1) as scheduler:
                inbox, engine = LiveInbox(), Watched("delta", slots=slots)
                blocked = threading.Barrier(slots + 1, timeout=3)
                release = threading.Event()
                def hold(job):
                    blocked.wait()
                    if not release.wait(3):
                        raise TimeoutError("barrier not released")
                    return Reply('{"show":[1]}', 1, (80, 5), "stop")

                running = scheduler.submit(inbox.run, hold, engine)
                try:
                    inbox.post("organizer", "gate", 1, "北门")
                    if slots == 2:
                        inbox.post("inbox", "a", 1, "@我 核实安排")
                    blocked.wait()
                    inbox.post("chat", "question", 1, "我该去哪个门？")
                    inbox.post("control", "rules", 1, "暂停所有提醒")
                    self.assertTrue(engine.read_committed.wait(1), "waited for busy background jobs")
                    self.assertFalse(running.done())
                    self.assertEqual(engine.out["chats"][0]["answer"], "集合地点为北门。")
                finally:
                    release.set()
                    inbox.close()
                run = running.result(timeout=3)
                self.assertFalse(run["notifications"])
                self.assertEqual((run["dropped"], len(run["calls"])), (slots, slots))
                self.assertEqual(run["ingress"]["consumed"], slots + 2)

    def test_idle_and_closed_wake_the_consumer(self):
        with ThreadPoolExecutor(1) as scheduler:
            inbox, engine = LiveInbox(), Watched()
            future = scheduler.submit(inbox.run, self.fail, engine)
            try:
                inbox.post("chat", "question", 1, "有新消息吗？")
                self.assertTrue(engine.read_committed.wait(1))
            finally:
                inbox.close()
            self.assertEqual(len(future.result(timeout=2)["chats"]), 1)
            with self.assertRaises(RuntimeError):
                inbox.post("group", "k", 1, "late")
            with self.assertRaises(RuntimeError):
                inbox.run(self.fail, Watched())

    def test_bounded_queue_reserves_capacity_reports_rejections_and_does_not_reorder(self):
        inbox = LiveInbox(capacity=3, reserve=1)
        inbox.post("organizer", "gate", 1, "北门", issued=-50)
        inbox.post("inbox", "a", 1, "@我 请核对材料")
        with self.assertRaises(TimeoutError):
            inbox.post("probe", "case", 1, "33", timeout=0)
        inbox.post("control", "rules", 1, "暂停所有提醒", timeout=0)
        with self.assertRaises(TimeoutError):
            inbox.post("chat", "question", 1, "温度是多少？", timeout=0)
        inbox.close()
        run = inbox.run(self.fail, DialogueEngine("delta"))
        self.assertEqual([e[1] for e in run["log"][:3]], ["organizer", "inbox", "control"])
        self.assertFalse(run["notifications"])
        self.assertEqual([run["ingress"][k] for k in ("accepted", "consumed", "peak", "rejected")], [3, 3, 3, 2])
        self.assertFalse(run["ingress"]["complete"])
        m = measure(run)
        self.assertIsNone(savings(m, dict(total_tokens=100, invalid=0)))
        self.assertEqual(m["ingress_rejected"], 2)

    def test_timer_keeps_working_after_all_sources_close(self):
        inbox = LiveInbox()
        inbox.post("inbox", "a", 1, "@我 请核对材料")
        inbox.close()
        run = inbox.run(lambda job: Reply('{"show":[1]}', 1, (80, 5), "stop"), Watched(window=20))
        self.assertEqual(run["notifications"][0]["key"], "a")
        self.assertGreaterEqual(run["calls"][0]["start"], 10)
        self.assertTrue(run["ingress"]["complete"])

    def test_source_stamp_and_sequence_are_not_replaced_or_forged(self):
        inbox = LiveInbox(max_events=2)
        with self.assertRaises(ValueError):
            inbox.post("organizer", "gate", 1, "东门", issued=10**9)
        first = inbox.post("organizer", "gate", 1, "北门", issued=-2)
        second = inbox.post("screen", "gate", 8, "南门", issued=-5)
        self.assertLessEqual(first.at, second.at)
        self.assertEqual((first.issued, second.issued), (-2, -5))
        with self.assertRaises(OverflowError):
            inbox.post("group", "other", 1, "too many")
        inbox.close()
        engine = Watched("rule_first")
        run = inbox.run(self.fail, engine)
        self.assertEqual(engine.state.place, first)
        self.assertEqual(len(run["notifications"]), 1)
        self.assertEqual(run["ingress"]["rejected"], 1)

    def test_close_unblocks_a_producer_waiting_on_capacity(self):
        box = LiveInbox(capacity=2, reserve=1)
        box.post("inbox", "a", 1, "@我 通知")
        with ThreadPoolExecutor(1) as p:
            blocked = p.submit(box.post, "inbox", "b", 1, "later", timeout=10)
            box.close()
            with self.assertRaises(RuntimeError):
                blocked.result(timeout=1)

    def test_delivery_under_concurrent_posts_has_no_missing_sequence(self):
        box = LiveInbox(capacity=8, reserve=2)
        seen = []
        class LogReceipts(Watched):
            def arrive(self, e):
                seen.append(e)
                super().arrive(e)
        def send(i):
            for seq in range(1, 301):
                box.post("group", "echo-" + str(i), seq, "工作消息", timeout=3)
        with ThreadPoolExecutor(5) as workers:
            future = workers.submit(box.run, self.fail, LogReceipts("rule_first"))
            box.post("control", "prefs", 1, "暂停所有提醒")
            try:
                producers = [workers.submit(send, i) for i in range(4)]
                for p in producers:
                    p.result(timeout=5)
            finally:
                box.close()
            run = future.result(timeout=3)
        self.assertTrue(run["ingress"]["complete"])
        self.assertEqual(len(seen), 1201)
        self.assertEqual(len({e.identity for e in seen}), len(seen))
        self.assertTrue(all(a.at <= b.at for a, b in zip(seen, seen[1:])))
        self.assertLessEqual(run["ingress"]["peak"], 8)
        self.assertEqual(run["calls"], [])

    def test_timer_and_later_wakeup_while_still_open(self):
        class Timed(Watched):
            fired = threading.Event()
            def publish(self, *args):
                super().publish(*args)
                self.fired.set()
        inbox = LiveInbox()
        engine = Timed("rule_first", window=20)
        with ThreadPoolExecutor(1) as scheduler:
            running = scheduler.submit(inbox.run, self.fail, engine)
            try:
                e = inbox.post("inbox", "x", 1, "@我 计划变动")
                self.assertTrue(engine.fired.wait(1))
                self.assertGreaterEqual(engine.out["notifications"][0]["at"], e.at + 10)
                inbox.post("chat", "read", 1, "有新消息吗？")
                self.assertTrue(engine.read_committed.wait(1))
            finally:
                inbox.close()
            self.assertIn("@我 计划变动", running.result(timeout=1)["chats"][0]["answer"])
