"""Archive only consumed evidence. Test delayed and conflicting arrivals before reuse."""
import unittest

from eventlab.domain import Event
from eventlab.model import Reply
from eventlab.runtime import Engine
from experiments.endurance import replay_late, tick
from experiments.retention import ArchiveEngine


def post(seq, text, at=0, key="x"):
    return Event(at, "group", key, seq, text)


class RetentionTests(unittest.TestCase):
    def test_no_time_to_live_can_be_inferred_from_silence(self):
        self.assertEqual((replay_late(False), replay_late(True)), (0, 1))

    def test_latest_revision_prevents_late_promotion_and_allows_new_work(self):
        normal, compact = Engine("rule_first"), ArchiveEngine({})
        for engine in (normal, compact):
            engine.arrive(post(2, "已撤销"))
            tick(engine, 2000)
            for i, (seq, text) in enumerate([(1, "@我 已失效"), (2, "已撤销"), (2, "@我 同版本冲突"),
                                             (3, "@我 新的任务")]):
                engine.arrive(post(seq, text, 3600000+i))
                tick(engine, 3600000+i)
            self.assertEqual([n["text"] for n in engine.out["notifications"]], ["@我 新的任务"])
        self.assertEqual(normal.out, compact.out)

    def test_unsampled_or_in_flight_work_cannot_be_discarded(self):
        engine = ArchiveEngine({})
        for i in range(9):
            engine.arrive(post(1, "消息", key=f"post-{i}"))
        engine.flush(2000)
        job = engine.take(2000)
        self.assertEqual(len(engine.state.latest), 9)
        engine.arrive(post(2, "@我 修订", 2020, "post-1"))
        engine.flush(2020)
        engine.finish(job, 2000, 2100, Reply("旧摘要"))
        self.assertTrue(engine.out["digests"][0]["substituted"])
        self.assertEqual(set(engine.state.latest), {("group", "post-0"), ("group", "post-1")})
        self.assertEqual(len(engine.state.index), 7)

    def test_invalid_or_withdrawn_summary_leaves_evidence(self):
        for revoke in (False, True):
            engine = ArchiveEngine({})
            engine.arrive(post(1, "仍需核查"))
            engine.flush(2000)
            job = engine.take(2000)
            if revoke:
                engine.arrive(Event(2020, "control", "scope", 1, "暂停所有提醒"))
            engine.finish(job, 2000, 2300, Reply("测试摘要", finish_reason="stop" if revoke else "length"))
            self.assertFalse(engine.state.index)
            self.assertIn(("group", "x"), engine.state.latest)

    def test_one_dense_window_is_not_bounded_by_the_sample_count(self):
        engine = ArchiveEngine({})
        for i in range(5000):
            engine.arrive(post(1, "进度", key=f"m-{i}"))
        tick(engine, 2000)
        self.assertEqual(engine.out["digests"][0]["size"], 5000)
        self.assertEqual((len(engine.state.latest), len(engine.state.index)), (4992, 8))
