"""For the lead's isolated merged tree. Local synthetic input, no model or service."""
from copy import deepcopy
from dataclasses import replace
import unittest

from eventlab import replay
from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.hub import EventHub
from eventlab.ingress import LiveInbox
from eventlab.integrated import IntegratedSession
from eventlab.owner import OwnerInput
from eventlab.session import Source


ASK_NAME = "请在低于 １９ 箱时提醒我。"
ASK_BOUND = "麻烦给货位 4 设置个个人预警。"
SPECS = {"bay4": MeterSpec("货位 4", "空余", "箱", 99, 4, 1000)}
RANGES = {"bay4": (5, 80)}


class _Script:
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.plan and (deadline is None or self.plan[0][0] <= deadline):
            self.now, action = self.plan.pop(0)
            action()
        elif deadline is not None:
            self.now = max(self.now, deadline)
        else:
            self.close()


class _Box(_Script, LiveInbox):
    pass


class _Hub(_Script, EventHub):
    pass


class _Desk:
    def __init__(self, integrated=False, permit=True, specs=SPECS):
        self.notes, self.checks = [], []

        def grant(alias, op, amount, reading):
            self.checks.append((alias, op, amount))
            return permit

        opts = dict(warning_ranges=RANGES, warning_gate=grant, merge_ms=0,
                    receiver=lambda note: self.notes.append(note) is None, on_chat_limit="report")
        if integrated:
            self.box = _Hub("me", {}, mail={"letters": lambda *a: True})
            self.app = IntegratedSession(self.box, specs, **opts)
            self.post = self.app.owner.submit
        else:
            self.box = _Box()
            self.app = MeterSession(self.box, specs, capture=True, **opts)
            self.post = MeterOwner(self.box).post

    def play(self, *plan):
        self.box.plan = list(plan)
        result = self.app.run(None, max_calls=0)
        if self.app.capture:
            self.record = replay.snapshot(self.app)
            if replay.verify(*self.record) != result:
                raise AssertionError("capture differs from playback")
        return [n for n in self.notes if n.kind == "push"]


class FollowSlot(unittest.TestCase):
    def test_same_inputs_on_both_owner_ports(self):
        for integrated in (False, True):
            for initial, extra, limit in (
                (ASK_NAME, "货位 4。", 18), (ASK_NAME, "bay4", 18),
                (ASK_BOUND, "低于二十箱", 19), (ASK_BOUND, "空余不超过 ２１ 箱。", 21),
                (ASK_BOUND, "空余 < 19 箱", 18), (ASK_BOUND, "界限是空余≤20箱", 20),
            ):
                with self.subTest(integrated=integrated, extra=extra):
                    d = _Desk(integrated)
                    port = d.app.open("bay4")
                    pushes = d.play((1, lambda: d.post(1, initial)), (4, lambda: d.post(2, extra)),
                                    (6, lambda: port.post(1, 6, limit)),
                                    (8, lambda: port.post(2, 8, 4)))
                    self.assertEqual(d.checks, [("bay4", "set", limit), ("bay4", "push", limit)])
                    self.assertEqual([n.at for n in pushes], [6, 8])
                    self.assertIn("个人预警", pushes[0].text)
                    self.assertIn("偏低", pushes[1].text)
                    controls = [n for n in d.notes if n.kind == "control"]
                    self.assertEqual([n.origin for n in controls], [("manual", 1), ("manual", 2)])

    def test_failed_grant_does_not_replace_alarm(self):
        d = _Desk(permit=False)
        port = d.app.open("bay4")
        sent = d.play((1, lambda: d.post(1, ASK_NAME)), (2, lambda: d.post(2, "bay4")),
                      (4, lambda: port.post(1, 4, 17)), (6, lambda: port.post(2, 6, 4)))
        self.assertEqual(d.checks, [("bay4", "set", 18)])
        self.assertEqual([n.at for n in sent], [6])
        self.assertIn("偏低", sent[0].text)

    def test_another_port_cannot_answer_or_erase_the_pending_turn(self):
        for integrated in (False, True):
            for other_text in ("设备是货位 4", "货位 4", "查看设备关注", ASK_BOUND):
                with self.subTest(integrated=integrated, other=other_text):
                    d = _Desk(integrated)
                    other = MeterOwner(d.box, "other")
                    d.play((1, lambda: d.post(1, ASK_NAME)),
                           (2, lambda: other.post(2, other_text)),
                           (3, lambda: d.box.mailbox("letters").post("msg", 1, "设备是货位 4", direct=False)
                            if integrated else Source(d.box, "inbox").post("msg", 1, "设备是货位 4")),
                           (5, lambda: d.post(2, "bay4")))
                    self.assertEqual(d.checks, [("bay4", "set", 18)])
                    self.assertTrue(any(n.origin == ("manual", 2) and "18 箱" in n.text
                                        for n in d.notes if n.kind == "control"))

    def test_independent_prompts_and_another_queued_port(self):
        d = _Desk()
        other = MeterOwner(d.box, "second")
        d.play((1, lambda: (d.post(1, ASK_NAME), other.post(1, ASK_BOUND))),
               (2, lambda: other.post(2, "空余不超过21箱")), (3, lambda: d.post(2, "货位 4")))
        self.assertEqual(d.checks, [("bay4", "set", 21), ("bay4", "set", 18)])

    def test_never_promote_plain_chat_or_an_expired_or_prequeued_answer(self):
        for integrated in (False, True):
            for case in ("question", "ordinary", "prequeued", "issued", "expired", "gap", "work"):
                with self.subTest(integrated=integrated, case=case):
                    d = _Desk(integrated)
                    plan = [(10, lambda: d.post(1, ASK_NAME))]
                    if case == "prequeued":
                        plan = [(10, lambda: (d.post(1, ASK_NAME), d.post(2, "货位 4")))]
                    elif case == "ordinary":
                        plan.append((11, lambda: OwnerInput(d.box).post(2, "货位 4")))
                    elif case == "issued":
                        plan.append((11, lambda: d.post(2, "货位 4", issued=9)))
                    elif case == "expired":
                        plan.append((45010, lambda: d.post(2, "货位 4")))
                    elif case == "gap":
                        plan.append((11, lambda: d.post(3, "货位 4")))
                    else:
                        line = "问 货位 4" if case == "question" else "查看待办"
                        plan.append((11, lambda: d.post(2, line)))
                    plan.append((plan[-1][0]+1, lambda: d.post(4 if case=="gap" else 3, "设备是货位 4")))
                    d.play(*plan)
                    self.assertEqual(d.checks, [])

    def test_bound_data_must_be_complete_and_agree_with_registration(self):
        for bad in ("低于20", "20箱", "空余约20箱", "空余低于20升", "容量低于20箱",
                    "低于20箱吗？", "低于20箱或10箱", "低于20.5箱", "低于一百二箱",
                    "低于20箱，今晚有效", "他说空余低于20箱", "“低于20箱”", "低于4箱"):
            with self.subTest(bad=bad):
                d = _Desk()
                d.play((1, lambda: d.post(1, ASK_BOUND)), (3, lambda: d.post(2, bad)))
                self.assertEqual(d.checks, [])

    def test_reserved_work_and_ambiguous_alias_never_choose_a_target(self):
        for label in ("查看待办", "上一条", "确认 1", "R2", "问 测试", "查设备 甲"):
            with self.subTest(label=label):
                d = _Desk(specs={"bay4": MeterSpec(label, "空余", "箱", 99, 4, 1000)})
                d.play((1, lambda: d.post(1, ASK_NAME)), (2, lambda: d.post(2, label)))
                self.assertFalse(d.checks)
        d = _Desk(specs={**SPECS, "other": MeterSpec("bay4", "余量", "箱", 99, 4, 1000)})
        d.play((1, lambda: d.post(1, ASK_NAME)), (2, lambda: d.post(2, "bay4")))
        self.assertFalse(d.checks)

    def test_one_attempt_and_snapshot_cannot_be_relabelled(self):
        d = _Desk()
        def answer():
            d.post(2, "bay4")
            with self.assertRaises(ValueError):
                d.post(2, "bay4")
        d.play((1, lambda: d.post(1, ASK_NAME)), (2, answer), (3, lambda: d.post(3, "设备是货位 4")))
        self.assertEqual(d.checks, [("bay4", "set", 18)])
        events, info = d.record
        self.assertEqual(events[1].value, "设备是bay4")
        for altered in (replace(events[1], key="other"), replace(events[1], source="chat"),
                        replace(events[1], value="bay4")):
            with self.assertRaises((RuntimeError, ValueError)):
                replay.verify([events[0], altered, *events[2:]], info)
        changed = deepcopy(info)
        changed["meters"]["owner_controls"].remove(2)
        with self.assertRaises((RuntimeError, ValueError)):
            replay.verify(events, changed)
        self.assertEqual(d.checks, [("bay4", "set", 18)])

    def test_inflight_old_answer_does_not_acquire_an_offer_even_in_same_tick(self):
        # Simulate a full inbox: the producer has a fully formed request but
        # admission only completes just after receipt, in the same clock tick.
        for integrated in (True, False):
            for reply in ("设备是货位 4", "货位 4"):
                with self.subTest(integrated=integrated, reply=reply):
                    d = _Desk(integrated)
                    prepared = []
                    admit = d.box._admit

                    def first():
                        d.post(1, ASK_NAME)
                        def hold(offer, timeout, **kw):
                            prepared.append((offer, timeout, kw))
                            return offer
                        d.box._admit = hold
                        try:
                            d.post(2, reply)
                        finally:
                            d.box._admit = admit

                    def second():
                        self.assertIn("还缺设备", d.notes[0].text)
                        (event, timeout, kw), = prepared
                        admit(event, timeout, **kw)
                    d.play((5, first), (5, second))
                    self.assertEqual(d.checks, [])

    def test_field_that_also_names_a_device_is_not_a_selector(self):
        specs = {**SPECS, "other": MeterSpec("空余", "余量", "箱", 99, 4, 1000)}
        for reply, allowed in (("空余低于20箱", False), ("界限是空余低于20箱", False),
                               ("低于20箱", True)):
            with self.subTest(reply=reply):
                d = _Desk(specs=specs)
                d.play((1, lambda: d.post(1, ASK_BOUND)), (2, lambda: d.post(2, reply)))
                self.assertEqual(d.checks, [("bay4", "set", 19)] if allowed else [])
