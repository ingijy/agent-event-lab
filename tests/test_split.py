"""A split cannot earn a lower latency by losing work or by seeing future messages."""
from itertools import groupby
from pathlib import Path
import unittest

from eventlab.domain import Event
from experiments.run_mixed import prepare
from experiments.split import LIMITS, Split, schedule


def release(mode, size):
    engine = Split("local", "音响", mode)
    for n in range(size):
        engine.arrive(Event(n*30, "group", f"m-{n}", 1, "调整音量" + str(n)))
        engine.flush(n*30)
    engine.flush(2000)
    jobs = [engine.take(2000) for _ in range(len(engine.pending))]
    if engine.unstarted:
        raise AssertionError
    return jobs


class SplitTests(unittest.TestCase):
    def test_full_chunks_and_remainder_are_conserved(self):
        for n in range(1, 33):
            ref, held, early = (release(m, n) for m in "ABC")
            for jobs in (ref, held, early):
                self.assertEqual([e.key for j in jobs for e in j.events], [f"m-{i}" for i in range(n)])
                self.assertTrue(all(j.ready >= j.events[-1].at for j in jobs))
            self.assertEqual([j.messages() for j in held], [j.messages() for j in early])
            self.assertEqual([j.ready for j in held], [j.ready for j in ref for _ in j.events[::4]])

    def test_release_and_prompt_scope(self):
        self.assertEqual([j.ready for j in release("A", 8)], [210])
        self.assertEqual([j.ready for j in release("B", 8)], [210, 210])
        self.assertEqual([j.ready for j in release("C", 8)], [90, 210])
        self.assertNotIn("调整音量4", str(release("C", 8)[0].messages()))

    def test_same_work_in_two_orders_no_excess_requests(self):
        root = Path(__file__).resolve().parents[1]
        for name, data in (("example", prepare("example", root)),
                           ("development", {key: [dict(profiles=["甲", "乙"], messages=["短消息"]*24)]*3
                                            for key in ("06", "10")})):
            jobs = list(schedule(data))
            self.assertEqual(len(jobs), 84 if name == "example" else 36)
            if name == "example":
                self.assertEqual([(r[0], *r[2:]) for r in jobs[:42]], [(r[0], *r[2:]) for r in jobs[42:][::-1]])
            total = 1
            for _, rows in groupby(jobs, key=lambda v: v[:2]):
                three = list(rows)
                self.assertEqual(sorted(r[-1] for r in three), list("ABC"))
                self.assertTrue(all(r[2:5] == three[0][2:5] for r in three))
                for _, _, arm, role, events, tag in three:
                    engine = Split(arm, role, tag)
                    for e in events:
                        engine.arrive(e)
                        engine.flush(e.at)
                        if engine.reads:
                            engine.commit_reads(engine.prepare_reads(e.at), e.at, e.at)
                    total += len(engine.pending)
            self.assertEqual(total, LIMITS[name])
