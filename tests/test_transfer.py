"""These checks use only public inputs. Keep labels and private corpus out of the runner."""
import itertools
import unittest

from eventlab.triage import ReviewEngine, eligible, feed
from experiments.run_transfer import FORMATS, POLICIES, plan


class TransferTests(unittest.TestCase):
    def test_equal_design_in_both_orders(self):
        for case in range(6):
            a, b = plan(case), plan(case, True)
            self.assertCountEqual(a[1 if case == 0 else 0:], itertools.product(POLICIES, FORMATS))
            self.assertEqual(a[1 if case == 0 else 0:], list(reversed(b[1 if case == 0 else 0:])))
            self.assertEqual(a.count(("idle", "vote")), int(not case))

    def test_admission_is_a_text_comparison_not_a_delivery(self):
        self.assertFalse(eligible("two", "负责维护的同学请确认", "设备保障"))
        self.assertTrue(eligible("one", "请查一下设定", "设备保障"))
        self.assertFalse(eligible("two", "请查一下设置的设定", "设备保障"))
        self.assertTrue(eligible("two", "今天的安排，@我 请看公告", "设备保障"))
        self.assertTrue(eligible("two", "报表已准备好了，＠我", "设备保障"))
        self.assertFalse(eligible("two", "请@我们的朋友", "设备保障"))
        self.assertTrue(eligible("two", "设备已经修好", "设备保障"))
        self.assertFalse(eligible("screen", "设备已经修好", "设备保障"))

    def test_actor_output_is_total_and_maps_to_the_right_message(self):
        eng = ReviewEngine("two", "车辆管理", protocol="owner")
        for e in feed(["早上好", "车辆交给行政组负责", "管理制度没变", "车辆管理岗，请登记发车时间"]):
            if e.source == "group":
                eng.arrive(e)
        eng.flush(400)
        job = eng.take(400)
        self.assertEqual(eng.out["excluded"], ["m-0"])
        self.assertEqual(job.select('{"3":"我","1":"他","2":"无"}'), [job.cards[-1]])
        self.assertEqual(job.cards[-1].key, "group/m-3")
        for invalid in ('{"1":"他"}', '{"1":"我","2":"无","3":"是"}', '{"1":"他","2":"无","3":1}'):
            with self.assertRaises(ValueError):
                job.select(invalid)
