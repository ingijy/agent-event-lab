"""A visible prompt is not consent. Exercise public keyboards and the receiver."""
import unittest

from eventlab import replay
from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.hub import EventHub
from eventlab.integrated import IntegratedSession
from eventlab.mailboxes import Mailboxes
from eventlab.session import Session


class Clock:
    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.plan and (deadline is None or self.plan[0][0] <= deadline):
            self.now, call = self.plan.pop(0)
            call()
        elif deadline is not None:
            self.now = max(self.now, deadline)
        else:
            self.close()


class Timeline(Clock, Mailboxes):
    def __init__(self):
        self.plan, self.now = [], 0
        super().__init__({"desk": lambda *_: True}, explicit_recipients=True)


class Desk(Clock, EventHub):
    def __init__(self):
        self.plan, self.now = [], 0
        super().__init__("me", {}, mail={"desk": lambda *_: True})


SPECS = {"store": MeterSpec("库存台", "余箱", "箱", 100, 5, 30000),
         "spare": MeterSpec("备货区", "余箱", "箱", 80, 2, 30000)}
WORDS = "我盯库存台，往后箱子只剩24箱就提醒我。"
PICK = "确认预警 1-1"


class ConfirmedWarnings(unittest.TestCase):
    def check_path(self, *, integrated=False, first=WORDS, mode="", delay=1, command=PICK):
        q = Desk() if integrated else Timeline()
        notes, checks = [], []

        def gate(alias, operation, limit, reading):
            checks.append((q.now, alias, operation, limit))
            return mode != "deny" or operation != "set"

        def receive(n):
            notes.append(n)
            if mode == "during" and n.kind == "control" and n.origin == ("manual", 1):
                post(2, command)
            return True

        cls = IntegratedSession if integrated else MeterSession
        app = cls(q, SPECS, warning_ranges={"store": (6, 60), "spare": (3, 65)},
                  warning_gate=gate, receiver=receive, on_chat_limit="report",
                  merge_ms=0, window=5, capture=not integrated)
        post = app.owner.submit if integrated else MeterOwner(q).post
        other = MeterOwner(q, "other")

        def start():
            post(1, first)
            if mode == "early":
                post(2, command)

        q.plan.append((100, start))
        if mode == "aba":
            q.plan.extend([(102, lambda: other.post(1, "预警 store <= 17 箱")),
                           (104, lambda: other.post(2, "预警 store 撤销"))])
        if mode == "unrelated":
            q.plan.append((102, lambda: other.post(1, "预警 spare <= 19 箱")))
        if mode == "another":
            q.plan.append((102, lambda: other.post(1, WORDS)))
        if mode == "change":
            q.plan.append((102, lambda: post(2, "预警 spare 查看")))
        if mode == "mail":
            q.plan.append((102, lambda: q.mailbox("desk").post("s", 1, command, direct=True)))
        if mode not in ("early", "during", "mail", "silent"):
            reply = other.post if mode in ("other", "another") else post
            q.plan.append((100 + delay, lambda: reply(3 if mode == "change" else 2, command)))
        q.plan.append((111 + delay, lambda: MeterOwner(q, "read").post(1, "预警 store 查看")))
        result = app.run(None, max_calls=0)
        self.assertEqual(result["calls"], 0)
        if not integrated:
            self.assertEqual(replay.verify(*replay.snapshot(app)), result)
        final = [v for _, alias, action, v in checks if (alias, action) == ("store", "show")]
        return notes, final[-1], checks

    def test_same_request_same_receipts_at_both_keyboards(self):
        for integrated in (False, True):
            for index, limit in ((1, 24), (2, 23)):
                with self.subTest(integrated=integrated, limit=limit):
                    notes, actual, checks = self.check_path(integrated=integrated, command=f"确认预警 1-{index}")
                    self.assertEqual(actual, limit)
                    self.assertEqual(notes[0].origin, ("manual", 1))
                    self.assertIn(f"确认预警 1-{index} ｜ 库存台（store）降至 {limit} 箱或以下时提醒我", notes[0].text)
                    self.assertIn(f"不超过 {limit} 箱", notes[1].text)
                    self.assertEqual(checks[0], (101, "store", "set", limit))

    def test_stale_other_early_or_unauthorized(self):
        for mode in ("early", "during", "other", "another", "aba", "deny", "mail", "change", "silent"):
            with self.subTest(mode=mode):
                notes, final, checks = self.check_path(mode=mode, delay=10)
                self.assertIsNone(final)
                if mode != "deny":
                    self.assertFalse(any(row[2:] == ("set", 24) for row in checks))
        for text in ("好", "1", "确认预警 1-3", "确认预警 2-1", "确认预警 1-1 再改", "设备是库存台"):
            with self.subTest(reply=text):
                self.assertIsNone(self.check_path(command=text)[1])
        self.assertEqual(self.check_path(mode="unrelated", delay=10)[1], 24)
        self.assertEqual(self.check_path(delay=44999)[1], 24)
        self.assertIsNone(self.check_path(delay=45000)[1])

    def test_policy_query_offers_a_read_never_an_edit(self):
        text = "想核实一下，库存台现在设的是剩几箱就给我报？"
        for route in (False, True):
            notes, final, checks = self.check_path(first=text, integrated=route)
            self.assertIn("查询库存台（store）的个人预警", notes[0].text)
            self.assertIsNone(final)
            self.assertEqual([op for _, _, op, _ in checks], ["show", "show"])

    def test_reply_in_a_quote_or_condition_is_not_a_write(self):
        for text in ("转述：库存台低于20箱就提醒我。", "同事的库存台低于20箱就提醒我。",
                     "只查一次库存台余箱", "如果库存台低于20箱，通知我。",
                     "库存台低于20箱叫我，今晚有效。", "库存台和备货区都剩20箱就叫我。"):
            with self.subTest(text=text):
                notes, final, checks = self.check_path(first=text)
                self.assertIsNone(final)
                self.assertFalse(any(n.text.startswith("请核对，以下选项") for n in notes))
                self.assertFalse(any(op == "set" for _, _, op, _ in checks))


class RoleReceipts(unittest.TestCase):
    def test_identical_copy_roles_do_not_erase_another_duty(self):
        old = "晚班由老周负责，你仅抄送。"
        for initial, message, expected in (
            ("", "交接前，清点改派给小陆。您仅抄送。", 0),
            ("", "交接前，清点改派给您。小陆仅抄送。", 1),
            ("", "把返修单改派给小唐，质检记录你只需知悉。", 1),
            ("", "返修单已改派给小唐，质检记录你只需知悉。", 0),
            ("", "去叫小林负责点货，车次表你只需知悉。", 1),
            ("", "小林负责点货，车次表你只需知悉。", 0),
            ("", "你仅抄送，立即交给季晨。", 1),
            (old, "晚班负责人不变，六点前把钥匙送到门卫室。", 1),
            (old, "晚班负责人不变，六点前由老周送钥匙到门卫室。", 0),
            (old, "去签字，请按原分工处理。", 1),
            (old, "晚班负责人不变。警报已确认。", 1),
        ):
            with self.subTest(message=message):
                q, notes = Timeline(), []
                app = Session(q, "focus", track_mail=True, window=2, capture=True,
                              receiver=lambda n: notes.append(n) is None)
                port = q.mailbox("desk")
                if initial:
                    q.plan.append((10, lambda: port.post("r", 1, initial, direct=True)))
                q.plan.append((400, lambda: port.post("r", 2 if initial else 1, message, direct=True)))
                result = app.run(None, max_calls=0)
                self.assertEqual(replay.verify(*replay.snapshot(app)), result)
                self.assertEqual(len([n for n in notes if n.kind == "push"]), expected)
