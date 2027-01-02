"""Scoped notification settings from an authenticated, local owner turn."""
from contextlib import contextmanager
from queue import Queue
from concurrent.futures import ThreadPoolExecutor
import unittest

from eventlab.hub import EventHub, Feed, Watch
from eventlab.topics import FocusOwner, FocusSession


class RegistrySettings(unittest.TestCase):
    def exercise(self, commands, *, batch=False, grant=True, second=None):
        receipts, answers, calls = [], Queue(), []
        rows = {"x":dict(version=1,value=11),"y":dict(version=1,value=12)}
        box = EventHub("owner", {"sensor":Feed(rows.get, lambda person,key,v,p: grant or p=="push"),
                                "local":Feed(lambda k:dict(version=1,value=13), lambda *a: True)},
                       watches={"sensor":Watch("<",15,"余卷（卷）"), "local":Watch("<",20,"空位（个）")},
                       device_watches=("sensor",), public_rules=("sensor", "local"))
        @contextmanager
        def gate(request):
            calls.append(request)
            yield True
        def receiver(note):
            receipts.append(note)
            if note.kind != "push":
                answers.put(note)
            return True
        app = FocusSession(box, work="local", status_sources=("sensor","local"),window=100,
                           readings=[("sensor","x","甲仓 · 余卷（卷）"),
                                     ("sensor","y",second or "乙仓 · 余卷（卷）"),
                                     ("local","free","本地 · 空位（个）")],
                           topic_gate=gate, receiver=receiver)
        owner = FocusOwner(box)
        with ThreadPoolExecutor(1) as pool:
            done = pool.submit(app.run,None,max_calls=0)
            try:
                for i,c in enumerate(commands,1):
                    if c=="*":
                        port=box.port("sensor")
                        if batch:
                            port.refresh(["x","y"])
                        else:
                            for name in ("x","y"):
                                port.notify(name)
                        box.port("local").notify("free")
                    else:
                        owner.submit(i,c)
                        answers.get(timeout=3)
            finally:
                box.close()
            self.assertEqual(done.result(5)["calls"],0)
        return [r.text for r in receipts if r.kind=="push"], [r.text for r in receipts if r.kind!="push"]

    def test_device_scope_only(self):
        for batch in (False, True):
            with self.subTest(batch=batch):
                pushes, notices = self.exercise(("关闭设备关注","*","M1"),batch=batch)
                self.assertIn("已关闭", notices[0])
                self.assertIn("11", notices[-1])
                self.assertEqual(len(pushes),1)
                self.assertIn("空位", pushes[0])

    def test_no_overreach_after_a_specific_mute(self):
        for command in ("暂停 M1 提醒", "请暂停甲仓的余卷提醒"):
            with self.subTest(command=command):
                pushes, notes = self.exercise((command, "关闭设备关注", "恢复设备关注", "*", "M1"))
                self.assertIn("甲仓",notes[0])
                self.assertIn("11",notes[-1])
                self.assertEqual(len(pushes),2)
                self.assertFalse(any("甲仓" in p for p in pushes))
                self.assertTrue(any("乙仓" in p for p in pushes))
                self.assertTrue(any("空位" in p for p in pushes))
        pushes, _ = self.exercise(("暂停 M1 提醒", "恢复 M1 提醒", "*"))
        self.assertEqual(len(pushes),3)

    def test_untrusted_or_ambiguous_target_keeps_both(self):
        for text,second in (("暂停余卷提醒",None),("暂停甲仓余卷提醒","甲仓 · 余卷（卷）"),
                            ("不要暂停 M1 提醒",None), ("暂停 M1 提醒，顺便停掉其他的",None)):
            with self.subTest(text=text):
                pushes, _ = self.exercise((text,"*"),batch=True,second=second)
                self.assertEqual(len(pushes),3)

    def test_muting_cannot_authorize_or_undo_the_outer_filter(self):
        _, notices = self.exercise(("关闭设备关注", "*", "M1"),grant=False)
        self.assertNotIn("11",notices[-1])
        pushes, notes = self.exercise(("/停", "恢复设备关注", "*", "M1"))
        self.assertFalse(pushes)
        self.assertFalse(any("11" in n for n in notes))

    def test_setting_explains_why_there_will_be_no_alert(self):
        _, notes = self.exercise(("暂停 M1 提醒", "条件 M1", "监测设置", "条件 M2"))
        self.assertIn("暂停", notes[1])
        self.assertIn("甲仓", notes[2])
        self.assertNotIn("暂停", notes[3])

    def test_pending_scope_does_not_replay_on_resume(self):
        pushes, _ = self.exercise(("*", "关闭设备关注", "恢复设备关注"))
        self.assertEqual(len(pushes),1)
        self.assertIn("空位",pushes[0])
