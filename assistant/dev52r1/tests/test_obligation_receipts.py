"""Do not discard the user's last known instruction during a silent gap."""
from collections import deque
from dataclasses import replace
import unittest

from eventlab import replay
from eventlab.owner import OwnerInput
from eventlab.session import Session
from test_assignments import item, Local, run


def notices(notes):
    return [(n.at, n.reference, n.previous) for n in notes if n.kind == "push"]


class ObligationReceipts(unittest.TestCase):
    def test_no_timer_after_refusal_but_reconsider_on_fresh_update(self):
        for state in ("done", "cancelled", "other"):
            end = item(2, state="active" if state == "other" else state,
                       assignee="peer" if state == "other" else "staff",
                       push=False, read=False, invalidate=False)
            for bulk in (False, True):
                with self.subTest(state=state, bulk=bulk):
                    notes, app = run((0, item()), (150, end), (600, end),
                                     (710, replace(end, revision=3, invalidate=True)),
                                     (820, replace(end, revision=4, invalidate=True)), (1010, "/查"),
                                     bulk=bulk)
                    self.assertEqual(notices(notes), [(50, "R1", None), (760, "R1", None)])
                    self.assertEqual([k[1:] for k in app._mail_checks if k[2] == "invalidate"],
                                     [[5, "invalidate", False], [8, "invalidate", True]])

    def test_silently_returned_action_does_not_need_repeating(self):
        for gap in (item(2, text="暂时换办别的事。"), item(2, state="done"),
                    item(2, assignee="peer"), replace(item(2), text="", assignee=None, state="unverified", read=False, push=False)):
            gap = replace(gap, read=False, push=False, invalidate=False)
            for back_at in (185, 400):
                with self.subTest(state=gap.state, back=back_at):
                    notes, app = run((0, item()), (150, gap), (back_at, item(3)),
                                     (600, "查来信 检票钳"), (800, item(4, state="done")), (990, "/查"))
                    self.assertEqual(notices(notes), [(50, "R1", None), (850, "R1", None)])
                    self.assertIn("R1", [getattr(n, "reference", None) for n in notes if n.kind == "answer"])
                    self.assertNotIn("暂时换办", str(app.events))

    def test_correct_once_then_push_the_actual_new_instruction(self):
        hidden = item(2, text="秘密甲", push=False, read=False, invalidate=False)
        later = item(3, text="秘密乙", push=False, read=False)
        notes, app = run((0, item()), (200, hidden), (400, later),
                         (600, replace(later, revision=4)), (800, item(5, text="交第三册。")),
                         (970, item(6, state="done")), (1150, "/查"))
        self.assertEqual(notices(notes), [(50, "R1", None), (450, "R1", None),
                                          (850, "R2", None), (1020, "R2", None)])
        self.assertNotIn("秘密", str(replay.snapshot(app)) + str(notes))
        self.assertNotIn("撤回", [n for n in notes if n.at == 450][0].text)

    def test_replacement_points_to_actual_reference(self):
        notes, _ = run((0, item()), (160, item(2, text="改了", push=False, invalidate=False)),
                       (310, item(3, text="最新指令")), (550, "/查"))
        self.assertEqual(notices(notes), [(50, "R1", None), (360, "R3", "R1")])

    def test_when_the_owner_read_the_intermediate_version_it_was_not_silent(self):
        notes, _ = run((0, item()), (160, item(2, text="新稿校对", push=False, invalidate=False)),
                       (240, "查来信 新稿校对"), (410, item(3)), (650, "/查"))
        self.assertEqual([n.reference for n in notes if n.kind == "answer" and n.at == 240], ["R2"])
        self.assertEqual(notices(notes), [(50, "R1", None), (460, "R3", "R2")])

    def test_pause_during_final_invalidation_read(self):
        for denied_first in (False, True):
            table, injected, notes = {}, [], []

            def read(key):
                if box.now == 450 and not injected:
                    injected.append(True)
                    owner.post(1, "暂停邮件提醒")
                return table[key]

            box = Local("staff", {"counter": read})
            owner = OwnerInput(box)
            box.table = table
            box.sync = box.tasks("counter").notify
            steps = [(0, item())]
            if denied_first:
                steps.append((160, item(2, state="done", invalidate=False)))
            steps.extend([(400, item(3, state="done")), (660, lambda _: owner.post(2, "恢复邮件提醒")),
                          (860, lambda _: owner.post(3, "/查"))])
            box.steps = deque(steps)
            app = Session(box, window=100, method="rule_first", track_mail=True,
                          receiver=lambda n: notes.append(n) is None, on_chat_limit="report")
            app.run(None, max_calls=0)
            self.assertEqual(injected, [True])
            self.assertEqual(notices(notes), [(50, "R1", None)])

    def test_never_recover_across_manual_mute_or_unseen_gap(self):
        done = item(2, state="done", invalidate=False)
        notes, _ = run((0, item()), (150, done), (300, "暂停邮件提醒"), (430, "恢复邮件提醒"),
                       (550, item(3, state="done")), (770, "/查"))
        self.assertEqual(notices(notes), [(50, "R1", None)])
        notes, _ = run((0, item()), (150, done),
                       (400, item(4, push=False, read=False)), (640, "/查"))
        self.assertEqual(notices(notes), [(50, "R1", None), (450, "R1", None)])

    def test_full_record_stop_is_the_same_with_work_controls_enabled(self):
        for control in (None, "local"):
            table, seen = {}, []
            box = Local("staff", {"counter": table.get})
            box.table = table
            box.sync = box.tasks("counter").notify
            box.steps = deque([(0, item()), (210, item(2, state="cancelled", invalidate=False)),
                               (430, item(3, text="隐藏的下一位", assignee="peer", read=False)),
                               (650, lambda b: None)])
            app = Session(box, window=100, method="rule_first", track_mail=True,
                          work=control, capture=True, receiver=lambda n: seen.append(n) is None)
            report = app.run(None, max_calls=0)
            self.assertEqual(notices(seen), [(50, "R1", None), (480, "R1", None)])
            self.assertIn("已失效", seen[-1].text)
            self.assertNotIn("下一位", seen[-1].text)
            self.assertNotIn("不再直接提到你", seen[-1].text)
            events, meta = replay.snapshot(app)
            self.assertEqual(report, replay.verify(events, meta))
            self.assertNotIn("下一位", str(meta) + str(events))
            meta["recipients"][-1][-1]["delivered"] = True
            with self.assertRaises(ValueError):
                replay.verify(events, meta)
