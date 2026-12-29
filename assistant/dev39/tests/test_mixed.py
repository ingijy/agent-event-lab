import unittest
from pathlib import Path

from eventlab.domain import Event
from eventlab.triage import Review
from experiments.mixed import ARMS, Mixed, stream
from experiments.run_mixed import LIMIT, prepare, schedule


class MixedTests(unittest.TestCase):
    def test_public_pairs_have_the_same_source_stream_and_input_budget(self):
        pairs = list(schedule(prepare("example", Path(__file__).resolve().parents[1])))
        self.assertEqual(len(pairs), 12)
        self.assertEqual([p[2] for p in pairs[:6]], list(ARMS))
        self.assertEqual([p[2] for p in pairs[6:]], list(ARMS[1:] + ARMS[:1]))
        self.assertTrue(all(p[-1] == pairs[0][-1] for p in pairs))
        self.assertEqual(sum(LIMIT.values()), 1441)

    def test_no_location_or_unearned_grant_carries_over(self):
        m = Mixed("change", "印务")
        self.assertIsNone(m.state.place)
        with self.assertRaises(ValueError):
            m.arrive(Event(0, "control", "user", 1, "恢复全部提醒"))

    def test_release_priority_changes_order_only_and_cannot_jump_a_chat(self):
        work = {}
        for name in ("window", "priority"):
            m = Mixed(name, "制图")
            for i in range(8):
                m.arrive(Event(i, "group", f"m-{i}", 1, "图纸变更"))
            m.arrive(Event(9, "organizer", "gate", 1, "北门"))
            m.arrive(Event(10, "chat", "q", 1, "给出两个整数"))
            m.flush(10)
            chat = m.take(10)
            self.assertEqual(chat.kind, "chat")
            jobs = [m.take(10), m.take(10)]
            self.assertEqual(isinstance(jobs[0], Review), name == "window")
            self.assertEqual(m.unstarted, 0)
            work[name] = {isinstance(j, Review): (j.messages(), j.response_schema()) for j in jobs}
        self.assertEqual(work["window"], work["priority"])

    def test_same_group_coverage_and_source_attribution_while_arrivals_run_ahead(self):
        events = stream(["请印务负责人清点材料"]*24)
        self.assertEqual(len(events), 43)
        for arm in ARMS:
            with self.subTest(arm=arm):
                m = Mixed(arm, "印务")
                for e in events:
                    m.arrive(e)
                    m.flush(e.at)
                    if m.reads:
                        m.commit_reads(m.prepare_reads(e.at), e.at, e.at)
                self.assertEqual(m.state.place.value, "北门")
                self.assertIn("样机演示", m.out["chats"][1]["answer"])
                jobs = [m.take(3000) for _ in range(len(m.pending))]
                groups = [j for j in jobs if isinstance(j, Review)]
                self.assertEqual([e for j in groups for e in j.events], [e for e in events if e.source=="group"])
                self.assertEqual(len(groups), 24 if arm in ("raw", "change") else 3)
                self.assertEqual(sum(not j.cards and j.kind=="event" for j in jobs), 11 if arm=="raw" else 0)
                self.assertEqual(m.unstarted, 0)
                self.assertEqual(len(m.out["notifications"]), 3 if arm in ("local", "filter") else 0)

    def test_outdated_screen_does_not_change_the_user_turn_or_review_pane(self):
        m = Mixed("local", "印务")
        for e in stream(["场地就绪"]):
            m.arrive(e)
            m.flush(e.at)
        self.assertEqual([(x["key"], x["at"]) for x in m.out["notifications"]],
                         [("gate", 130), ("urgent", 180), ("case", 780)])
        self.assertEqual(m.state.place.issued, 130)
        self.assertTrue(m.state.fresh_sample(1080))
        self.assertFalse(m.state.fresh_sample(1081))
