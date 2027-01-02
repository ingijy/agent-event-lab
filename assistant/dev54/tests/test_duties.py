"""Contract tests at the public consumer, including actual receiver writes."""
import unittest

from eventlab import replay
from eventlab.duties import Basis, DutyBoard
from eventlab.facts import Watch
from eventlab.hub import EventHub
from eventlab.owner import OwnerInput
from eventlab.session import Session
from test_access_receipts import Timeline


POST = "A", "交班人"
ALL = {"read", "push", "invalidate"}


class Duties(unittest.TestCase):
    def setUp(self):
        self.allowed = ALL.copy()
        self.asked = []
        self.notes = []

        def permit(who, basis, purpose):
            self.asked.append((who, basis, purpose))
            return who == "me" and purpose in self.allowed

        self.board = DutyBoard(permit)
        self.box = Timeline("me", {"work": self.board.feed})
        self.board.bind(self.box, "work")
        self.owner = OwnerInput(self.box)

    def run_steps(self, *steps):
        def receive(note):
            self.notes.append(note)
            return True

        self.box.steps = list(steps)
        app = Session(self.box, window=20, work="local", capture=True, track_mail=True,
                      receiver=receive)
        result = app.run(None, max_calls=0)
        self.assertEqual(result["calls"], 0)
        self.assertEqual(result, replay.verify(*replay.snapshot(app)))
        return [(n.reference, n.mail_status, n.previous) for n in self.notes if n.kind == "push"]

    def test_post_has_two_keys_and_a_roster_change_fans_out_automatically(self):
        b = self.board
        def start():
            b.roster("B", POST[1], 88, "me")
            b.roster("A", "代收", 91, "me")
            self.assertEqual(b.job("a", 1, *POST, "核实装配单")[0].status, "unresolved")
            b.job("b", 40, *POST, "清点备用件")
            b.job("x", 1, "B", "代收", "不相关私信")
        changes = self.run_steps(
            (0, start), (100, lambda: b.roster(*POST, 1, "me")),
            (260, lambda: b.roster(*POST, 2, "someone")),
            (430, lambda: b.roster(*POST, 1, "me")),
            (540, lambda: b.roster(*POST, 3, "me")),
            (760, lambda: b.job("b", 41, *POST, state="done")),
            (920, lambda: b.job("b", 40, *POST, "失效命令")))
        self.assertEqual([i[1] for i in changes], ["current"]*2 + ["unavailable"]*2 +
                         ["current"]*2 + ["unavailable"])
        self.assertEqual({i[0] for i in changes[2:4]}, {"R1", "R2"})
        self.assertIn(changes[-1][0], ("R3", "R4"))
        body = str(self.notes)
        for private in ("不相关私信", "失效命令", "someone"):
            self.assertNotIn(private, body)
        self.assertTrue(all(100 <= n.at < 400 or 540 <= n.at for n in self.notes))

    def test_replace_post_and_unlink_old_versions_and_duplicates(self):
        b = self.board
        new = ("B", "代收")
        def setup():
            b.roster(*POST, 300, "me")
            b.roster(*new, 1, "me")
            b.job("a", 5, *POST, "旧工序")
        def check():
            self.assertEqual(b.roster(*POST, 301, "other"), ())
            self.assertEqual(b.job("a", 5, *POST, "迟到旧文"), ())
            b.refresh(["a", "a"])
        changes = self.run_steps(
            (0, setup), (160, lambda: b.job("a", 6, *new, "新工序")),
            (290, check), (430, lambda: b.roster(*new, 2, "me")),
            (560, lambda: b.job("a", 7, *new, "新工序")),
            (680, lambda: b.job("a", 8, *new, state="cancelled")))
        self.assertEqual(changes, [("R1", "current", None), ("R2", "current", "R1"),
                                   ("R2", "unavailable", None)])
        self.assertNotIn("迟到旧文", str(self.notes))
        self.assertIn(("me", Basis("a", 7, *new, 2), "push"), self.asked)

    def test_current_authority_must_cover_both_inputs_at_use(self):
        b = self.board
        def start():
            b.roster(*POST, 1, "me")
            b.job("a", 1, *POST, "需要核实")
        def restore():
            self.allowed.update(ALL)
            b.refresh()
        def revoke():
            self.allowed.clear()
            b.roster(*POST, 2, "other")
        changes = self.run_steps(
            (0, start), (1, self.allowed.clear),
            (150, lambda: self.owner.work(1, "查看待办")),
            (300, restore), (440, revoke),
            (580, lambda: self.owner.work(2, "R1")))
        self.assertEqual(changes, [("R1", "current", None)])
        self.assertTrue(all(n.at >= 300 for n in self.notes if n.kind == "push"))
        self.assertTrue(all("需要核实" not in n.text for n in self.notes if n.kind != "push"))
        self.assertIn(("me", Basis("a", 1, *POST, 2), "invalidate"), self.asked)

    def test_withdrawal_of_evidence_and_disputed_edition(self):
        b = self.board
        def start():
            b.roster(*POST, 1, "me")
            b.job("a", 1, *POST, "检查胶带")
        def disputed():
            self.assertEqual(b.roster(*POST, 1, "other")[0].status, "unresolved")
            self.assertEqual(b.roster(*POST, 1, "me"), ())
        changes = self.run_steps(
            (0, start), (120, disputed), (230, lambda: b.roster(*POST, 2, "me")),
            (350, lambda: b.roster(*POST, 3, None)),
            (460, lambda: b.roster(*POST, 4, "me")),
            (580, lambda: b.job("a", 1, *POST, "冲突私文")),
            (720, lambda: b.job("a", 1, *POST, "检查胶带")),
            (840, lambda: self.owner.work(1, "查看待办")),
            (960, lambda: b.job("a", 2, *POST, "已查证的处理")))
        self.assertEqual(changes[:5], [("R1", "current", None), ("R1", "unavailable", None),
                                        ("R2", "current", None), ("R2", "unavailable", None),
                                        ("R3", "current", None)])
        self.assertNotIn("冲突私文", str(self.notes))
        self.assertNotIn("检查胶带", str([n for n in self.notes if n.at >= 580]))
        self.assertIn("已查证的处理", self.notes[-1].text)
        for n in self.notes:
            if getattr(n, "mail_status", None) == "unavailable":
                self.assertIn("核实", n.text)

    def test_intersection_of_lifetimes_and_nonoverlap(self):
        b = self.board
        def start():
            b.job("a", 1, *POST, "夜班登记", start=60, until=650)
            b.job("b", 1, *POST, "作废交接", start=400, until=820)
            b.roster(*POST, 1, "me", start=180, until=400)
        changes = self.run_steps((0, start), (180, self.box.advance), (400, self.box.advance),
                                 (660, b.refresh))
        self.assertEqual(changes, [("R1", "current", None), ("R1", "unavailable", None)])
        self.assertNotIn("作废交接", str(self.notes))
        self.assertIn("夜班登记", self.notes[0].text)
        self.assertTrue(180 <= self.notes[0].at < 400 <= self.notes[1].at)

    def test_capacity_error_leaves_latest_facts_pending_without_an_unbounded_retry(self):
        b = DutyBoard(lambda *a: True)
        box = EventHub("me", {"work": b.feed}, capacity=1, reserve=0)
        b.bind(box, "work")
        b.roster(*POST, 1, "me")
        b.job("a", 1, *POST, "第一条")
        with self.assertRaises(TimeoutError):
            b.job("a", 2, *POST, "修正", timeout=0)
        box.pop_due(box.clock())
        self.assertEqual(b.flush(timeout=0)[0].key, "a")
        self.assertEqual(b.flush(timeout=0), ())
        self.assertEqual(box.pop_due(box.clock()).value, "修正")
        box.close()

    def test_invalid_or_unbound_updates_do_not_mutate_records(self):
        b = DutyBoard(lambda *args: 1)
        with self.assertRaises(RuntimeError):
            b.roster(*POST, 1, "me")
        with self.assertRaises(ValueError):
            b.bind(EventHub("me", {"a": b.feed, "b": b.feed}), "a")
        with self.assertRaises(ValueError):
            b.bind(EventHub("me", {"a": b.feed}, watches={"a": Watch(">", 0, "表")}), "a")
        box = EventHub("me", {"a": b.feed})
        b.bind(box, "a")
        with self.assertRaises(ValueError):
            b.bind(box, "a")
        for job in (lambda: b.job("a", 2, *POST), lambda: b.roster(*POST, False, "me"),
                    lambda: b.roster(*POST, 2, " me"), lambda: b.job("a", 1, *POST, "正文", due=-1),
                    lambda: b.job("a", 2, *POST, "正文", start=8, until=8),
                    lambda: b.job("a", 1, *POST, "正文", state="push")):
            with self.assertRaises(ValueError):
                job()
        b.roster(*POST, 1, "me")
        self.assertEqual(b.job("a", 1, *POST, "受限内容")[0].status, "inactive")
        self.assertNotIn("受限内容", box.pop_due(box.clock()).value)
        box.close()
