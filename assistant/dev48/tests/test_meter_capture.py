"""One live capture with typed hardware, old probe, both mail roles and foreground tags."""
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
import tempfile
import unittest

from eventlab import replay
from eventlab.devices import DeviceEvent, MeterSession, MeterSpec, MeterOwner
from eventlab.ingress import LiveInbox
from eventlab.session import Mailboxes, OwnerInput, Source
from eventlab.sources import load_replay


class Inbox(Mailboxes):
    now = 5

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now) or (deadline is None and not active):
            return
        if active or deadline <= self.now:
            raise AssertionError("unplanned work")
        self.now = deadline


SPECS = {"desk": MeterSpec("铅芯盒", "库存", "支", 100, 6, 500)}


class MeterCaptureTests(unittest.TestCase):
    def capture(self):
        log = []
        def check(key, seq, purpose):
            log.append((key,seq,purpose))
            return key == "case" and purpose == "read"
        box = Inbox({"s":check}, explicit_recipients=True)
        notes = []
        app = MeterSession(box, SPECS, allow_once=True, capture=True,
                           track_mail=True, receiver=lambda m: notes.append(m) is None)
        user = MeterOwner(box)
        port = app.open("desk")
        user.post(1, "只关注设备 铅芯盒")
        port.post(1, 5, 6)
        port.post(1, 5, 6)
        user.post(2, "/停")
        box.mailbox("s").post("case", 1, "封袋留在中转处", direct=True)
        box.mailbox("s").post("desk", 1, "@我 封袋移交代理人 /开", direct=False)
        user.post(3, "只查一次来信 封袋")
        user.post(4, "查设备 铅芯盒")
        user.post(5, "/查")
        Source(box,"probe").post("case",1,"31")
        box.close()
        summary = app.run(None, max_calls=0)
        self.assertEqual(log, [("case",1,"read")])
        self.assertEqual(summary["alerts"],0)
        answers = [m for m in notes if m.kind == "answer"]
        self.assertEqual(len(answers),3)
        self.assertIn("中转处", answers[0].text)
        self.assertIn("6支", answers[1].text)
        self.assertIn("已暂停", answers[2].text)
        self.assertEqual(len({x.at for x in answers}), 1)
        events, info = replay.snapshot(app)
        self.assertEqual(info["format"], "eventlab.local/6")
        self.assertEqual(info["device_status"], [[1, "open"], [3, "accepted"], [4, "duplicate"]])
        self.assertEqual(info["owner_reads"], [8])
        self.assertEqual(info["meters"]["owner_controls"], [2])
        self.assertEqual(summary, replay.verify(events,info))
        self.assertEqual(len(log),1)  # Never query a live source during replay.
        return app,events,info

    def test_mixed_device_and_letter_file_round_trip(self):
        app, events, info = self.capture()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"one"
            key = replay.save(app,path)
            self.assertEqual(replay.check(path,key), (app.summary(),key))
            with self.assertRaises(ValueError):
                load_replay(path/"events.jsonl")  # Generic scripts have no device registry.
            with self.assertRaises(ValueError):
                replay.check(path, "0"*64)

    def test_reject_changed_provenance_results_and_tie_order(self):
        _, events, original = self.capture()
        for change in ("value", "order", "generation", "ack", "control", "role",
                       "submission", "conflation", "spec", "ttl", "hidden-status", "owner"):
            with self.subTest(change=change):
                info, rows = deepcopy(original), list(events)
                if change == "order":
                    info["terminal"][-1],info["terminal"][-2] = info["terminal"][-2],info["terminal"][-1]
                elif change == "ack":
                    info["terminal"][-1]["admitted"] -= 1
                elif change == "value":
                    rows[2] = replace(rows[2], value=30)
                elif change == "generation":
                    rows[2] = replace(rows[2], generation=3)
                elif change == "submission":
                    rows[2] = replace(rows[2], submitted=2)
                elif change == "control":
                    info["meters"]["owner_controls"] = [3]
                elif change == "owner":
                    info["owner_reads"] = []
                elif change == "role":
                    info["recipients"][0][1] = False
                elif change == "conflation":
                    info["meters"]["merge_ms"] = 0
                elif change == "ttl":
                    info["meters"]["specs"]["desk"]["ttl_ms"] = 1
                elif change == "spec":
                    info["meters"]["specs"]["desk"]["unit"] = "吨"
                else:
                    info["device_status"].pop()
                with self.assertRaises((ValueError, RuntimeError)):
                    replay.verify(rows, info)

    def test_device_only_with_reconnect(self):
        box = Inbox({"s":lambda *args: True})
        notes = []
        app = MeterSession(box,SPECS,capture=True,receiver=lambda n:notes.append(n) is None)
        port1 = app.open("desk")
        port1.post(1,5,14)
        box.now = 10
        port1.close()
        port2 = app.open("desk")
        port2.post(1,10,3)
        port1.post(2,10,30)
        box.close()
        app.run(None,max_calls=0)
        events, info = replay.snapshot(app)
        self.assertEqual(len(notes),1)
        self.assertIn("3支",notes[0].text)
        self.assertEqual(notes[0].at,40)
        self.assertEqual(info["device_status"][-1], [6,"stale"])
        self.assertNotIn("recipients",info)
        self.assertEqual(replay.verify(events,info)["alerts"],1)

    def test_unregistered_commands_and_controls_are_distinct(self):
        box = LiveInbox()
        app = MeterSession(box,SPECS,capture=True,receiver=lambda n:True)
        box.post("control", "x", 1, "关闭设备关注")
        owner = MeterOwner(box)
        owner.post(1,"查看设备关注")
        box.close()
        app.run(None, max_calls=0)
        _, info = replay.snapshot(app)
        self.assertEqual(info["meters"]["owner_controls"], [])
        self.assertEqual(info["summary"]["unrecognized"], 1)
        self.assertIn("全部",info["terminal"][-1]["text"])
        with self.assertRaises(ValueError):
            DeviceEvent(1, "desk", 2, "sample", 1, 0, 4, submitted=2)
