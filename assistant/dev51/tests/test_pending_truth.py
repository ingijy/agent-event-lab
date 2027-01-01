"""多来源查看待办。只用合成 SDK 输入和接收器确认的写出。

两处来源都叫件号 k。前置材料已办结时，登记处才轮到本人交票。
登记处只准本人主动看，不能补推。若查询和写出之间已有一件获准
任务入队，仍给出和两边都办结完全相同的空页，离开的人会漏交票。
可在核验后显示任务，也可说明结果尚不完整，不能越过队列或权限。

对照里的“空”只限这两份已送入的快照。外部尚未上报的任务未知。
从未获权的记录不要求报告存在、条数或理由。宿主的 issues() 不算
本人收到的答复。第二个查询用于查证第一条回复，不能代替第一条。
"""
import unittest

from eventlab import replay
from eventlab.hub import EventHub, Feed
from eventlab.session import OwnerInput, Session


TICKET = "闭馆前把存根交到三号窗口"
INCOMPLETE = r"不完整|不全|待核|无法核实|未核实|未处理完|处理中|排队|尚未|稍后|待更新|未同步|有更新|重新查"


class PendingTruth(unittest.TestCase):
    def pages(self, mode):
        gate = {"k": {"version": 1, "state": "open" if mode == "waiting" else "done"}}
        job = dict(version=1, participants=["lin"], text=TICKET, requires=[["gate", "k"]])
        if mode == "empty":
            job["completed_by"] = ["lin"]
        if mode == "unknown":
            del job["participants"]
        rights = set() if mode == "private" else {"read"}

        def grant(person, key, version, purpose):
            return (person, key, version) == ("lin", "k", 1) and purpose in rights

        hub = EventHub("lin", {
            "gate": Feed(gate.get, lambda p, k, v, why: why == "status",
                         columns={"version": "version", "state": "state"}),
            "desk": Feed({"k": job}.get, grant),
        })
        owner = OwnerInput(hub, "counter")
        hub.port("gate").notify("k")
        if mode == "queued":
            owner.work(1, "查看待办")
        result, = hub.port("desk").notify("k")
        if mode == "revoked":
            rights.clear()  # 录入时可以看，写给本人前已撤销。
        if mode != "queued":
            owner.work(1, "查看待办")
        owner.work(2, "查看待办")
        hub.close()  # 所有提交都已返回，第一条回执前就能观测到排队的任务。
        self.assertEqual(bool(hub.issues()), mode == "unknown")
        if mode == "unknown":
            self.assertEqual(result.issue, "unknown_audience")
        elif mode in ("queued", "visible", "revoked"):
            self.assertEqual(result.status, "active")
        else:
            self.assertEqual(result.status, "inactive")

        notes = []
        app = Session(hub, work="local", track_mail=True, capture=True,
                      receiver=lambda note: notes.append(note) is None)
        summary = app.run(None, max_calls=0)
        self.assertEqual(summary, replay.verify(*replay.snapshot(app)))
        self.assertEqual(summary["calls"], 0)
        self.assertFalse(any(note.kind == "push" for note in notes))
        if mode not in ("queued", "visible"):
            self.assertFalse(any(TICKET in note.text for note in notes), mode)
        pages = tuple("\n".join(note.text for note in notes if note.origin == ("counter", seq))
                      for seq in (1, 2))
        self.assertTrue(all(pages), (mode, pages))
        return pages

    def test_pending_read_only_work_cannot_look_settled(self):
        empty, again = self.pages("empty")
        self.assertEqual(empty, again)
        self.assertIn(TICKET, self.pages("visible")[0])
        first, second = self.pages("queued")
        self.assertIn(TICKET, second)
        self.assertNotEqual(first, empty, {"empty": empty, "queued": first, "later": second})
        if TICKET not in first:
            self.assertRegex(first, INCOMPLETE)

    def test_unknown_waiting_and_restricted_are_not_assignments(self):
        unknown = self.pages("unknown")[0]
        waiting = self.pages("waiting")[0]
        revoked = self.pages("revoked")[0]
        self.assertRegex(unknown, "经办人|归属|由谁")
        self.assertNotIn("不用处理", unknown)
        self.assertRegex(waiting, "等待|前置")
        self.assertRegex(revoked, INCOMPLETE)
        self.assertEqual(len({unknown, waiting, revoked, self.pages("empty")[0]}), 4)
        # 零授权不能要求宿主用差异暴露另一来源的私有任务。
        self.assertNotRegex(self.pages("private")[0], r"desk|R[0-9]+|[1-9][0-9]*\s*[件条项]")


if __name__ == "__main__":
    unittest.main()
