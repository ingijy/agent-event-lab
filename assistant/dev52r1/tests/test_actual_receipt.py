"""A source change, a visible correction and a permission update are different."""
import unittest

from eventlab import replay
from eventlab.duties import DutyBoard
from eventlab.hub import Feed
from eventlab.owner import OwnerInput
from eventlab.session import Session
from test_access_receipts import Timeline


class ActualReceipt(unittest.TestCase):
    def test_change_then_revoke_only_read_before_the_correction(self):
        for brief, changed, grant in [(True, True, True), (False, True, True),
                                      (True, False, True), (True, True, False)]:
            with self.subTest(brief=brief, changed=changed, grant=grant):
                def allow(who, ref, use):
                    if ref.version == 1:
                        return True
                    if use == "invalidate":
                        return grant or ref.roster_version == 1
                    return brief and ref.roster_version == 1 and use == "read"
                duty = DutyBoard(allow)
                hub = Timeline("me", {"site": duty.feed})
                duty.bind(hub, "site")
                post = ("楼内", "库管")
                duty.roster(*post, 1, "me")
                duty.job("k", 1, *post, "送到甲室")
                hub.steps = [
                    (100, lambda: duty.job("k", 2, *post, "改送乙室" if changed else "送到甲室")),
                    (102, lambda: duty.roster(*post, 2, "me")),
                    (160, duty.refresh)]
                notes = self.check_session(hub)
                pushes = [n for n in notes if n.kind == "push"]
                self.assertEqual([(n.at, n.reference, n.mail_status) for n in pushes],
                                 [(10, "R1", "current")] +
                                 ([(110, "R1", "unavailable")] if changed and grant else []))
                self.assertNotIn("乙室", str(notes))
                self.assertNotIn("甲室", str(pushes[1:]))

    def check_session(self, hub, method="rule_first", group=False):
        notes = []
        app = Session(hub, method=method, work="local", track_mail=True, capture=True,
                      group_resume=group, window=20, receiver=lambda n: notes.append(n) is None)
        stats = app.run(None, max_calls=0)
        self.assertEqual(stats, replay.verify(*replay.snapshot(app)))
        self.assertEqual(stats["calls"], 0)
        return notes

    def test_late_reassignment_in_the_check_is_not_an_acknowledgement(self):
        for method in ("rule_first", "focus"):
            for group in (False, True):
                for changed in (False, True):
                    with self.subTest(method=method, group=group, changed=changed):
                        old = dict(version=1, participants=["me"], text="去东台领料")
                        off = dict(version=2, participants=["other"], text="他人私文")
                        back = dict(old, version=3, text="去西台领料" if changed else old["text"])
                        snapshot = {"a": old}
                        feed = Feed(snapshot.get, lambda *args: True)
                        hub = Timeline("me", {"factory": feed})
                        port, owner = hub.port("factory"), OwnerInput(hub)
                        def change():
                            snapshot["a"] = off
                            port.notify("a")
                        def restore():
                            # A fresh lookup sees the return before the delayed signal.
                            snapshot["a"] = back
                            owner.work(2, "恢复全部事项提醒")
                        hub.steps = [(0, lambda: port.notify("a")),
                                     (100, lambda: owner.work(1, "暂停事项提醒")), (170, change),
                                     (300, restore), (380, lambda: port.refresh(["a"])),
                                     (500, lambda: owner.work(3, "R1"))]
                        notes = self.check_session(hub, method, group)
                        pushes = [n for n in notes if n.kind == "push"]
                        self.assertNotIn("他人私文", str(notes))
                        self.assertEqual([(n.reference, n.previous) for n in pushes],
                                         [("R1", None)] + ([("R2", "R1")] if changed else []))
                        self.assertEqual("东台" in notes[-1].text, not changed)
                        self.assertEqual("西台" in pushes[-1].text, changed)

    def test_only_correct_an_old_instruction_not_unseen_paused_work(self):
        for grant in (True, False):
            rows = {}
            hub = Timeline("me", {"local": Feed(rows.get, lambda who, key, rev, use:
                                                 grant or use != "invalidate")})
            owner, port = OwnerInput(hub), hub.port("local")
            def put(key, version, text):
                rows[key] = dict(version=version, participants=["me"], text=text)
                port.notify(key)
            hub.steps = [(0, lambda: put("k", 1, "14时在西门集合")),
                         (80, lambda: owner.work(1, "暂停事项提醒")),
                         (140, lambda: put("k", 2, "中间一次更改")),
                         (180, lambda: put("m", 1, "另一项从未见过的工作")),
                         (230, lambda: put("k", 3, "改到16时在南门集合")),
                         (310, lambda: owner.work(2, "恢复全部事项提醒"))]
            notes = self.check_session(hub, "focus", True)
            pushes = [n for n in notes if n.kind == "push"]
            self.assertEqual(len(pushes), 2)
            self.assertNotIn("中间一次更改", str(notes))
            self.assertNotIn("另一项", str(notes))
            self.assertIn("南门", pushes[-1].text)
            self.assertEqual(pushes[-1].previous, "R1" if grant else None)
            self.assertEqual("R1" in pushes[-1].text, grant)
            self.assertGreaterEqual(pushes[-1].at, 310)
            self.assertLess(notes.index(next(n for n in notes if n.origin == ("manual", 2))),
                            notes.index(pushes[-1]))

    def test_return_during_a_new_pause_after_the_receiver_already_wrote_the_stop(self):
        for mode in ("back", "closed", "lost_access", "read", "no_stop", "urgent_only"):
            with self.subTest(mode=mode):
                grants = {"read", "push"}
                if mode != "no_stop":
                    grants.add("invalidate")
                board = DutyBoard(lambda who, basis, use: use in grants)
                hub = Timeline("me", {"team": board.feed})
                board.bind(hub, "team")
                owner = OwnerInput(hub)
                board.roster("z", "t", 1, "me")
                board.job("work", 1, "z", "t", "给手稿补页码")
                def update():
                    if mode == "closed":
                        board.job("work", 2, "z", "t", state="done")
                    elif mode == "lost_access":
                        grants.remove("push")  # no notification, must recheck on write
                    elif mode == "read":
                        owner.work(2, "查看待办")
                finish = "只提醒紧急事项" if mode == "urgent_only" else "恢复全部事项提醒"
                hub.steps = [(80, lambda: board.roster("z", "t", 2, "other")),
                             (160, lambda: owner.work(1, "暂停事项提醒")),
                             (240, lambda: board.roster("z", "t", 3, "me")),
                             (280, lambda: board.job("fresh", 1, "z", "t", "第一次出现")),
                             (320, update), (460, lambda: owner.work(3, finish)),
                             (600, lambda: owner.work(4, "暂停事项提醒")),
                             (710, lambda: owner.work(5, "恢复全部事项提醒"))]
                notes = self.check_session(hub, "focus", True)
                pushed = [n for n in notes if n.kind == "push"]
                self.assertFalse(any("第一次出现" in n.text for n in pushed))
                self.assertEqual([p.mail_status for p in pushed], ["current"]
                                 + (["unavailable"] if mode != "no_stop" else [])
                                 + (["current"] if mode == "back" else []))
                if mode == "back":
                    self.assertIsNone(pushed[-1].previous)
                    self.assertNotEqual(pushed[-1].reference, pushed[0].reference)
                    self.assertIn("补页码", pushed[-1].text)
                    self.assertGreaterEqual(pushed[-1].at, 460)
                    self.assertLess(pushed[-1].at, 600)
                if mode == "read":
                    self.assertTrue(any(n.kind == "answer" and "补页码" in n.text for n in notes))

    def test_replaced_after_explicit_correction_not_matched_by_body(self):
        for transferred in (False, True):
            b = DutyBoard(lambda *args: True)
            hub = Timeline("me", {"work": b.feed})
            b.bind(hub, "work")
            owner = OwnerInput(hub)
            b.roster("south", "clerk", 1, "me")
            b.job("k", 1, "south", "clerk", "核对回执")
            def leave():
                b.roster("south", "clerk", 2, "other")
            def back():
                b.roster("south", "clerk", 3, "me")
            hub.steps = [(80, lambda: owner.work(1, "暂停事项提醒")), (130, leave),
                         (300, lambda: owner.work(2, "恢复全部事项提醒")),
                         (400 if transferred else 200, back)]
            hub.steps.sort(key=lambda row: row[0])
            notes = self.check_session(hub, "focus", True)
            pushes = [n for n in notes if n.kind == "push"]
            self.assertEqual([(n.reference, n.mail_status) for n in pushes],
                             [("R1", "current")] + ([("R1", "unavailable"),
                                                      ("R2", "current")] if transferred else []))
