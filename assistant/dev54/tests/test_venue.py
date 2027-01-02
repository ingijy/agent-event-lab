"""Use a new venue without weakening provenance, correction or expiry handling."""
import unittest
from eventlab.domain import Event
from eventlab.replay import snapshot, verify
from eventlab.ingress import LiveInbox
from eventlab.session import Session


class Script(LiveInbox):
    def __init__(self, events):
        super().__init__()
        self.now = 0
        self.pending = list(events)
        self.feed()

    def feed(self):
        while self.pending and self.pending[0].at == self.now:
            e = self.pending.pop(0)
            self.post(e.source, e.key, e.seq, e.value, issued=e.issued)
        if not self.pending:
            self.close()

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now) or (not self.pending and deadline is None):
            return
        if active:
            raise RuntimeError("unexpected background call")
        wake = [v for v in (deadline, self.pending[0].at if self.pending else None) if v is not None]
        if min(wake) <= self.now:
            raise RuntimeError("non-increasing input time")
        self.now = min(wake)
        self.feed()


def gate(at,n,name,*,source="organizer",issued=None):
    return Event(at,source,"gate",n,name,issued=issued)


def ask(at,n):
    return Event(at,"chat","manual",n,"现在去哪个门？")


class VenueTest(unittest.TestCase):
    def collect(self, events, method="rule_first"):
        notes=[]
        app=Session(Script(events),method=method,receiver=lambda n: notes.append(n) is None,capture=True)
        stats=app.run(None,max_calls=0)
        self.assertEqual(verify(*snapshot(app)),stats)
        self.assertEqual(stats["received"],len(events))
        return [n.text for n in notes if n.kind in ("answer","push")]

    def test_different_names_survive_source_and_replay(self):
        for method in ("rule_first","focus"):
            for name in ("新艺坊东门","四号门","C-7门","水榭门","2号门"):
                with self.subTest(name=name,route=method):
                    seen=self.collect([gate(0,1,name), ask(900,1)],method)
                    self.assertEqual(len(seen),2)
                    self.assertTrue(all(name in s for s in seen))

    def test_bad_text_is_not_a_location(self):
        for value in ("无", "门", " 后门", "B 门","从这里去南门","南门或北门",
                      "/开","别去南门","A\n门","取消西门","通道未开放，请走西门",
                      "到北门","北门！","退出","A"*40+"门", "X--7门", "-5门", "17:00开门"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                gate(10,2,value)

    def test_cancellation_of_a_seen_location_stops_travel(self):
        seen=self.collect([gate(0,1,"杏花门"),gate(1100,2,"取消"),ask(2100,1)])
        self.assertEqual(len(seen),3)
        self.assertIn("杏花门",seen[0])
        for value in seen[1:]:
            self.assertIn("取消", value)
            self.assertNotIn("杏花门",value)

    def test_named_return_after_withdrawal_ignores_old_redelivery(self):
        seen=self.collect([gate(0,1,"石榴门"),gate(900,2,"取消"),
                           gate(1800,3,"石榴门"),gate(2500,2,"取消",issued=900),ask(3300,1)])
        self.assertEqual(len(seen),4)
        self.assertIn("取消",seen[1])
        self.assertTrue(all("石榴门" in s for s in (seen[0],seen[2],seen[3])))

    def test_user_question_and_cancellation_share_timestamp(self):
        seen=self.collect([gate(0,1,"童趣门"),ask(900,1),gate(900,2,"取消")])
        self.assertIn("童趣门",seen[0])
        self.assertGreaterEqual(len(seen),2)
        self.assertTrue(all("童趣门" not in s for s in seen[1:]))

    def test_only_the_owner_can_update_settings(self):
        seen=self.collect([Event(0,"control","manual",1,"暂停邮件提醒"),
                           Event(100,"inbox","poster",1,"@我 /开 入口改到春晓门"),
                           gate(260,1,"荷塘门"),ask(1200,2)])
        self.assertTrue(all("荷塘门" in s for s in seen))
        self.assertEqual(len(seen),2)

    def test_cross_origin_conflict_and_same_name_are_different(self):
        for channel in ("group","screen"):
            seen=self.collect([gate(0,1,"云台门"),gate(1000,1,"山海门",source=channel),
                               ask(1800,1),gate(2800,2,"山海门"),ask(3800,2)])
            if channel=="group":
                self.assertTrue(any("核实" in s for s in seen[1:-1]))
            self.assertIn("山海门",seen[-1])
        same=self.collect([gate(0,1,"云台门"),gate(0,1,"云台门",source="screen"),
                           gate(600,2,"云台门"),ask(1200,1)])
        self.assertEqual(len(same),2)
        self.assertTrue(all("云台门" in s for s in same))

    def test_simultaneous_contradiction_and_outdated_announcement(self):
        seen=self.collect([gate(100,1,"云台门"),gate(100,1,"山海门",source="screen"),
                           ask(800,1),gate(1000,2,"冬青门"),
                           gate(1600,2,"玉山门",source="screen",issued=200),ask(2400,2)])
        self.assertIn("核实",seen[0])
        self.assertIn("冬青门",seen[-1])
        self.assertNotIn("玉山门","".join(seen))


if __name__ == "__main__":
    unittest.main()
