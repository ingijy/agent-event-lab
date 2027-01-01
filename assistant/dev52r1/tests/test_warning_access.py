"""A new grant starts a new conversation about that point only."""
from copy import deepcopy
from dataclasses import asdict
import unittest

from eventlab import replay
from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.integrated import IntegratedSession
from eventlab.session import WorkOptions
from test_confirmed_choice import Desk, Timeline, WORDS, SPECS


RULES = {"store": (6, 60), "spare": (3, 65)}
END = "把 store 上单独给我的余量提醒关了。"
ALERT = "库存台以后还剩 21 箱物品就该提醒我了，再少也得提醒。"
PICK = "确认预警 1-1"


class WarningAccess(unittest.TestCase):
    def scenario(self, *actions, integrated=False, edit=True, newer=False, rules=RULES):
        box = Desk() if integrated else Timeline()
        notes, checks = [], []

        def gate(alias, op, limit, reading):
            checks.append((alias, op, limit))
            return True

        opt = {"warning_choices": True} if newer else {}
        app = (IntegratedSession if integrated else MeterSession)(
            box, SPECS, warning_ranges=rules, warning_gate=gate, capture=not integrated,
            receiver=lambda n: notes.append(n) is None, merge_ms=0, on_chat_limit="report", **opt)
        post = app.owner.submit if integrated else MeterOwner(box).post
        seq = 0

        def issue(action):
            nonlocal seq
            if type(action) is str:
                seq += 1
                post(seq, action)
            elif callable(action):
                action(box, app, post)
            elif type(action) is tuple:
                for a in action:
                    issue(a)
            else:
                app.allow_warning_edits("store", action)
        if not edit:
            app.allow_warning_edits("store", False)
        box.plan = [(i * 10, lambda a=a: issue(a)) for i, a in enumerate(actions, 1)]
        result = app.run(None, max_calls=0)
        self.assertFalse(box.plan)
        self.assertEqual(result["calls"], 0)
        if not integrated:
            self.capture = replay.snapshot(app)
            self.assertEqual(replay.verify(*self.capture), result)
        self.written = notes
        return [n.text for n in notes], checks

    def test_supplemental_choices_require_an_explicit_answer(self):
        for integrated in (False, True):
            for query, pick, op in ((END, 1, "show"), (END, 2, "clear"),
                                    (ALERT, 1, 21), (ALERT, 2, 20)):
                with self.subTest(integrated=integrated, op=op):
                    common = dict(integrated=integrated, newer=True)
                    notes, checks = self.scenario(query, **common)
                    self.assertEqual(checks, [])
                    self.assertEqual(notes[0].count("确认预警 "), 2)
                    words, checks = self.scenario(query, f"确认预警 1-{pick}", **common)
                    if op == "clear":
                        self.assertIn("已撤销", words[1])
                        self.assertEqual(checks, [])
                    elif op == "show":
                        self.assertEqual(checks, [("store", "show", None)])
                    else:
                        self.assertEqual(checks, [("store", "set", op)])
        # The existing default is unchanged.
        self.assertNotIn("确认预警 ", self.scenario(END)[0][0])

    def test_ui_uses_only_written_choices_and_still_needs_explicit_selection(self):
        for via in (False, True):
            self.scenario(END, integrated=via, newer=True)
            message, = self.written
            self.assertIsInstance(message, WorkOptions)
            self.assertEqual(message.origin, ("manual", 1))
            self.assertEqual(message.choices, (PICK, "确认预警 1-2"))
            for choice in message.choices:
                self.assertIn(choice + " ｜ ", message.text)
            def short_code(box, app, post):
                with self.assertRaises(ValueError):
                    post(2, "/1")

            # Slash shortcuts belong to the UI. The SDK accepts only the
            # actual command chosen by the owner. A bare number is not one.
            self.scenario(END, short_code, integrated=via, newer=True)
            for reply in ("1", "算了"):
                self.scenario(END, reply, message.choices[1], newer=True, integrated=via)
                self.assertFalse(any("已撤销" in n.text for n in self.written))
            self.scenario(False, END, True, "预警 store 查看", newer=True, integrated=via)
            self.assertFalse(any(isinstance(n, WorkOptions) for n in self.written))

    def test_bind_by_measurement_not_by_literal_count(self):
        for text, offered in (
            ("库存台少于十五箱才提醒我，刚好15箱仍不需要。", True),
            ("库存台这回余量超过 30 箱了就提醒我。", False),
            ("库存台降到 15 箱提醒我，剩八箱时也提醒我。", False),
            ("库存台剩 14 箱的时候叫我，余量为 2 箱时也再提醒。", False),
            ("库存台以后还剩 20.5 箱再提醒我。", False)):
            with self.subTest(text=text):
                notes, checks = self.scenario(text, newer=True)
                self.assertEqual("确认预警 " in notes[0], offered)
                self.assertEqual(checks, [])

    def test_do_not_resolve_ambiguity_by_dropping_one_meaning(self):
        for text in (ALERT, "转述：" + END, "同事的" + END, ALERT + "同时低于12箱。",
                     ALERT + "今晚有效。", ALERT + "备货区也一样。"):
            with self.subTest(text=text):
                notes, checks = self.scenario(text, newer=True, rules={"store": (21, 50)})
                self.assertFalse(any("确认预警 " in s for s in notes))
                self.assertFalse(checks)

    def test_same_permission_after_an_interruption_is_a_new_grant(self):
        for via in (False, True):
            for actions in [(WORDS, False, True, PICK), ((WORDS, False, True), PICK),
                            (False, WORDS, True, PICK), (WORDS, (False, PICK, True)),
                            (("预警 store <= 17 箱", False, True),),
                            ((False, "预警 store <= 17 箱", True),),
                            ("请在低于 １９ 箱时提醒我。", False, True, "设备是库存台"),
                            (END, False, True, "确认预警 1-2")]:
                with self.subTest(via=via, actions=actions):
                    notes, checks = self.scenario(*actions, integrated=via, newer=True)
                    self.assertFalse(checks)
                    self.assertFalse(any("已撤销" in s for s in notes))
                    self.assertTrue(any("未变" in s for s in notes))

    def test_only_the_target_expires_and_a_new_instruction_works(self):
        def another(box, app, post):
            app.allow_warning_edits("spare", False)
            app.allow_warning_edits("spare", True)

        notes, checks = self.scenario(WORDS, True, another, PICK,
                                      False, True, "预警 store <= 19 箱")
        self.assertEqual(checks, [("store", "set", 24), ("store", "set", 19)])
        self.assertIn("不超过 19 箱", notes[-1])

    def test_revoked_control_still_allows_direct_withdrawal_and_base_alarm(self):
        def send(box, app, post):
            app.open("store").post(1, box.now, 4)
        notes, checks = self.scenario("预警 store <= 17 箱", False, "预警 store 查看",
                                      "预警 store 撤销", send, True, "预警 store 查看")
        self.assertEqual(checks, [("store", "set", 17), ("store", "show", None)])
        self.assertNotIn("17", notes[1])
        self.assertIn("已撤销", notes[2])
        self.assertIn("库存台", notes[3])
        self.assertIn("未设置", notes[-1])

    def test_offline_observations_are_bound_to_original_control(self):
        self.scenario(WORDS, False, True, PICK, "预警 store 查看")
        events, info = self.capture
        self.assertFalse(any("stamp" in asdict(e) for e in events))
        for index, value in ((0, 0), (1, "spare"), (2, True), (3, -1), (4, 1)):
            altered = deepcopy(info)
            header = altered["meters"]
            header["warning_policy"][0][index] = value
            altered["meter_input"] = replay.digest([altered["events"], header, altered.get("recipient_input")])
            with self.assertRaises(ValueError):
                replay.verify(events, altered)

    def test_unknown_point_and_nonboolean_decisions_are_refused(self):
        for options in ({"warning_choices": 1}, {"warning_choices": True, "warning_ranges": {}}):
            with self.assertRaises(ValueError):
                MeterSession(Timeline(), SPECS, **options)
        app = MeterSession(Timeline(), SPECS, warning_ranges={"store": (10, 60)})
        for target, on in [("spare", True), ("?", False), ("store", 1)]:
            with self.assertRaises(ValueError):
                app.allow_warning_edits(target, on)
