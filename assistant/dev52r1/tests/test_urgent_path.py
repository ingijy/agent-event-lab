"""Falsifiers for opt-in urgent delivery. Virtual clock, real intake and receipts."""
import unittest

from eventlab import replay
from eventlab.hub import EventHub, Feed, Watch
from eventlab.owner import OwnerInput
from eventlab.session import Session


class ClockHub(EventHub):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.actions and (deadline is None or self.actions[0][0] <= deadline):
            self.now, callback = self.actions.pop(0)
            callback()
        elif deadline is not None:
            self.now = max(self.now, deadline)
        else:
            self.close()


class Bench:
    def __init__(self, *, fast=True, on_write=None, bulk=False):
        self.rows, self.stamps, self.notes, self.blocked = {}, {}, [], set()
        self.bulk = bulk
        feeds = {
            "bind": Feed(self.rows.get, lambda person, key, version, use: (key, use) not in self.blocked),
            "seal": Feed(self.stamps.get, lambda *_: True,
                         columns={"version": "version", "state": "state"}),
            "gauge": Feed(lambda _: dict(version=1, value=2), lambda *_: True),
        }
        self.hub = ClockHub("u", feeds, lead_ms=500, watches={"gauge": Watch("<", 5, "余纸")})
        self.hub.actions = []
        self.owner = OwnerInput(self.hub)

        def receive(note):
            self.notes.append(note)
            if on_write:
                on_write(self, note)
            return True

        self.app = Session(self.hub, window=400, work="local", track_mail=True,
                           receiver=receive, capture=True, **({"urgent_on_ready": True} if fast else {}))

    def post(self, key, text, *, rev=1, urgent=True, **fields):
        row = dict(version=rev, participants=["u"], text=text)
        if urgent:
            row["due"] = self.hub.now + 300
        row.update(fields)
        self.rows[key] = row
        port = self.hub.port("bind")
        if self.bulk:
            port.refresh([key])
        else:
            port.notify(key)

    def seal(self, version, state):
        self.stamps["batch"] = dict(version=version, state=state)
        self.hub.port("seal").notify("batch")

    def run(self, *actions):
        self.hub.actions = list(actions)
        result = self.app.run(None, max_calls=0)
        self.record = replay.snapshot(self.app)
        if result != replay.verify(*self.record):
            raise AssertionError("replay differs")
        return [n for n in self.notes if n.kind == "push"]


class UrgentPath(unittest.TestCase):
    def test_release_while_ordinary_waits_and_old_policy_replays(self):
        for bulk in (False, True):
            for fast in (False, True):
                with self.subTest(bulk=bulk, fast=fast):
                    b = Bench(fast=fast, bulk=bulk)
                    b.seal(1, "open")
                    b.post("catalog", "宣称紧急的普通目录", urgent=False)
                    b.post("proof", "签收装订样", requires=[["seal", "batch"]])
                    notes = b.run((37, lambda: b.seal(2, "done")))
                    self.assertEqual([n.at for n in notes], [37 if fast else 200, 200])
                    self.assertIn("签收装订样", notes[0].text)
                    self.assertIn("普通目录", notes[1].text)
                    events, info = b.record
                    self.assertEqual("urgent_on_ready" in info, fast)
                    altered = dict(info)
                    if fast:
                        del altered["urgent_on_ready"]
                    else:
                        altered["urgent_on_ready"] = True
                    with self.assertRaises(ValueError):
                        replay.verify(events, altered)

    def test_only_bound_action_can_go_early(self):
        b = Bench()
        b.hub.port("gauge").notify("paper")
        b.post("first", "请确认封面", urgent=False)
        b.post("someone", "别人的急事", participants=["other"])
        b.blocked.add(("lookup", "push"))
        b.post("lookup", "仅供查阅")
        b.post("late", "请确认封面")
        notes = b.run()
        self.assertEqual([n.at for n in notes], [0, 200, 200])
        self.assertIn("紧急", notes[0].text)
        self.assertIn("余纸", notes[1].text)
        self.assertNotIn("紧急", notes[2].text)
        self.assertNotEqual(notes[0].reference, notes[2].reference)

    def test_no_push_from_an_incomplete_prefix_or_after_resume(self):
        for action in ("reassign", "revoke", "pause", "cancel", "downgrade"):
            with self.subTest(action=action):
                b = Bench()
                b.post("item", "待印书稿")
                for i in range(11):
                    b.post("x"+str(i), "他人任务", participants=["peer"])
                if action == "pause":
                    b.owner.work(1, "暂停事项提醒")
                    b.owner.work(2, "恢复全部事项提醒")
                elif action == "revoke":
                    b.blocked.add(("item", "push"))
                elif action == "cancel":
                    b.post("item", "待印书稿", rev=2, state="cancelled")
                elif action == "reassign":
                    b.post("item", "待印书稿", rev=2, participants=["peer"])
                else:
                    b.post("item", "待印书稿", rev=2, urgent=False)
                notes = b.run()
                self.assertEqual([n.at for n in notes], [200] if action == "downgrade" else [])

    def test_same_text_revision_and_other_key_at_a_read_boundary(self):
        for ask in ("work", "inbox"):
            with self.subTest(ask=ask):
                b = Bench()
                b.post("p", "纸色样张")
                b.post("p", "纸色样张", rev=2)
                b.post("q", "纸色样张")
                if ask == "work":
                    b.owner.work(1, "R2")
                else:
                    b.owner.post(1, "回查来信 R2")
                self.assertEqual([(n.reference, n.at) for n in b.run()], [("R3", 0)])
                self.assertEqual([getattr(n, "reference", None) for n in b.notes if n.kind == "answer"],
                                 ["R2"])

    def test_receiver_side_changes_beat_next_write(self):
        for reason in ("owner", "grant", "source"):
            def interrupt(b, note):
                if note.kind == "push" and "乙件" not in note.text:
                    if reason == "owner":
                        b.owner.work(1, "暂停事项提醒")
                    elif reason == "grant":
                        b.blocked.add(("second", "push"))
                    else:
                        b.post("second", "乙件", rev=2, participants=["peer"])
            with self.subTest(reason=reason):
                b = Bench(on_write=interrupt)
                b.post("first", "甲件")
                b.post("second", "乙件")
                notes = b.run()
                self.assertEqual([(n.reference, n.at) for n in notes], [("R1", 0)])
                self.assertNotIn("乙件", str(b.notes))

    def test_later_withdrawal_requires_one_body_free_correction(self):
        b = Bench()
        b.post("issue", "交付初校")
        notes = b.run((10, lambda: b.post("issue", "交付初校", rev=2, state="cancelled")))
        self.assertEqual([(n.at, n.reference, n.mail_status) for n in notes],
                         [(0, "R1", "current"), (210, "R1", "unavailable")])
        self.assertNotIn("交付初校", notes[1].text)

    def test_opt_in_is_not_truthiness(self):
        b = Bench()
        with self.assertRaises(TypeError):
            Session(b.hub, urgent_on_ready=1)
