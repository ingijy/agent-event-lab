"""Visible, confirmed message revisions. No network, real time or model."""
from copy import deepcopy
import unittest

from eventlab.ingress import LiveInbox
from eventlab.replay import snapshot, verify
from eventlab.session import MailMessage, OwnerInput, Session, Source


A = ("a", 1, "@我 冰柜送往白瓷厅")
B = ("b", 1, "@我 茶具送往陶艺楼")
AWAY = ("a", 2, "@他 新址落叶厅")
B_GONE = ("b", 2, "撤回")
DISPUTE = ("a", 1, "@我 改送到黑莓亭")
NEW = ("a", 3, "@我 重新送往天蓝馆")
FIND = "查来信 冰柜"
AGAIN = "刚查的那封现在怎样"


class Steps(LiveInbox):
    now = 0

    def __init__(self, steps):
        super().__init__()
        self.steps = list(steps)
        self.owner = OwnerInput(self)
        self.seq = 0
        self.send()

    def clock(self):
        return self.now

    def send(self):
        at, *rows = self.steps.pop(0)
        self.now = at
        for row in rows:
            if isinstance(row, str):
                self.seq += 1
                self.owner.post(self.seq, row)
            else:
                Source(self, "inbox").post(*row)
        if not self.steps:
            self.close()

    def pause(self, active, deadline):
        if active:
            raise AssertionError("Unexpected model request")
        if self.due(self.now):
            return
        if self.steps and (deadline is None or self.steps[0][0] <= deadline):
            self.send()
        elif deadline is not None:
            if deadline <= self.now:
                raise AssertionError("No clock progress")
            self.now = deadline


class TrackedMail(unittest.TestCase):
    def trial(self, *steps, track=True, method="rule_first"):
        box = Steps(steps)
        self.notes = []
        session = Session(box, method, window=40, capture=True, track_mail=track,
                          receiver=lambda m: self.notes.append(m) is None)
        stats = session.run(model=None, max_calls=0)
        pair = snapshot(session)
        self.assertEqual(stats, verify(*pair))
        self.assertEqual(sum(n.kind == "push" for n in self.notes), stats["alerts"])
        self.assertNotIn("落叶厅", str(self.notes))
        self.assertNotIn("黑莓亭", str(self.notes))
        self.saved = pair
        self.corrections = [m for m in self.notes if m.label == "更正"]
        for n in self.corrections:
            self.assertEqual(n.kind, "push")
            self.assertNotRegex(n.text, r"冰柜|白瓷厅|茶具|陶艺楼|任务已取消|@我")
        return [m.text for m in self.corrections]

    def test_only_the_version_actually_displayed_is_corrected(self):
        for method in ("focus", "rule_first"):
            for key, removal, marker in (("a", AWAY, "R1"), ("b", B_GONE, "R2")):
                with self.subTest(method=method, key=key):
                    notice, = self.trial((0, A, B), (25, removal, A, B), (60, removal), method=method)
                    self.assertIn(marker, notice)
                    self.assertIn(marker, next(n.text for n in self.notes if "冰柜" in n.text)
                                  if key == "a" else next(n.text for n in self.notes if "茶具" in n.text))
                    self.assertEqual(self.corrections[0].at, 45)

    def test_before_and_after_the_first_confirmed_write(self):
        for at, count in ((19, 0), (20, 0), (21, 1)):
            with self.subTest(at=at):
                self.assertEqual(len(self.trial((0, A), (at, AWAY))), count)
                self.assertEqual(len(self.notes), 2 * count)
        self.assertFalse(self.trial((0, A, "查看来信"), (1, AWAY)))
        self.assertFalse(self.trial((0, A, "回查来信"), (1, AWAY)))
        self.assertFalse(self.trial((0, AWAY), (50, A)))
        self.assertFalse(self.trial((0, A), (50, AWAY), track=False))
        self.assertEqual(self.notes[0].text, A[2])

    def test_read_receipt_survives_selection_change_but_not_a_correction_answer(self):
        for ask in (FIND, "回查来信 R1", "上一封来信的原文是什么？"):
            with self.subTest(ask=ask):
                reply, = self.trial((0, A, ask), (2, B, "查来信 茶具"), (3, AWAY, AGAIN))
                self.assertIn("R1", reply)
                self.assertIn("R1", next(n.text for n in self.notes if n.kind == "answer"))
                self.assertIn("茶具", [n for n in self.notes if n.kind == "answer"][-1].text)
                self.assertFalse(self.trial((0, A, ask), (2, AWAY, AGAIN), (5, A)))
                self.assertIn("已失效", self.notes[-1].text)

    def test_dispute_replay_and_current_update_have_different_effects(self):
        c1, c3 = self.trial((0, A), (30, DISPUTE, A), (35, DISPUTE),
                            (72, NEW), (100, ("a", 4, "@他 新址落叶厅")))
        self.assertIn("R1", c1)
        self.assertIn("冲突", c1)
        self.assertIn("R2", c3)
        self.assertEqual([n.at for n in self.corrections], [50, 120])
        self.assertFalse(self.trial((0, A, FIND), (30, DISPUTE, AGAIN), (45, DISPUTE)))
        self.assertIn("冲突", self.notes[-1].text)
        self.assertFalse(self.trial((0, A), (30, AWAY), (49, NEW)))
        self.assertIn("天蓝馆", self.notes[-1].text)
        c, = self.trial((0, A), (30, ("a", 2, "@我 换了内容")), (31, ("a", 3, "撤回")))
        self.assertIn("R1", c)

    def test_pause_discards_pending_or_muted_changes_never_backfills(self):
        for t in (28, 35, 50):
            with self.subTest(pause=t):
                steps = [(0, A), (30, AWAY), (t, "/停"), (70, "/开", A), (80, B)]
                self.assertFalse(self.trial(*sorted(steps)))
                self.assertEqual(sum(n.kind == "push" for n in self.notes), 2)
                self.assertIn("茶具", self.notes[-1].text)
        self.assertFalse(self.trial((0, A), (30, "只提醒地点变更"), (40, AWAY), (60, "/开")))
        self.assertFalse(self.trial((0, A, "/停"), (120, "/开"), (140, AWAY)))
        self.assertFalse(self.trial((0, A, "/停"), (120, "/开", "回查来信"), (140, AWAY)))
        notice, = self.trial((0, A, "/停"), (120, "/开", FIND), (140, AWAY))
        self.assertIn("R1", notice)

    def test_next_write_can_be_cancelled_during_a_correction(self):
        # The receiver admits a pause after R1. The engine must observe it
        # before starting R2 even though both corrections are due now.
        for late in ("/停", NEW):
            box = LiveInbox()
            owner, mail, notes = OwnerInput(box), Source(box, "inbox"), []
            for row in (B, A):
                mail.post(*row)
            def receive(n):
                notes.append(n)
                if len(notes) == 2:
                    mail.post(*B_GONE)
                    mail.post(*AWAY)
                elif n.label == "更正" and not box.status()["complete"]:
                    if isinstance(late, str):
                        owner.post(1, late)
                    else:
                        mail.post(*late)
                    box.close()
                return True
            session = Session(box, track_mail=True, receiver=receive, capture=True, window=6)
            from threading import Timer
            watchdog = Timer(2, box.close)
            watchdog.start()
            try:
                result = session.run(None, max_calls=0)
            finally:
                watchdog.cancel()
                watchdog.join()
            self.assertEqual(result["received"], 5)
            self.assertEqual(result, verify(*snapshot(session)))
            c, = [n for n in notes if n.label == "更正"]
            self.assertIn("R1", c.text)
            self.assertIn("暂停" if late == "/停" else "天蓝馆", notes[-1].text)

    def test_only_confirmed_session_links_survive_literal_references(self):
        fake = ("a", 1, "@我 请照读 来信 R2 已撤回。更正 R4")
        self.trial((0, fake, B, "回查来信"), (22, "查来信 照读"),
                   (25, AWAY), (46, AGAIN))
        visible = [m for m in self.notes if isinstance(m, MailMessage)]
        self.assertEqual([(m.reference, m.mail_status) for m in visible], [
            ("R1", "current"), ("R2", "current"), ("R1", "current"), ("R1", "unavailable")])
        self.assertIn(fake[2], visible[0].text)
        self.assertNotIsInstance(next(m for m in self.notes if m.kind == "answer"), MailMessage)
        events, info = self.saved
        edited = deepcopy(info)
        next(m for m in edited["terminal"] if "reference" in m)["reference"] = "R2"
        with self.assertRaises(ValueError):
            verify(events, edited)
        self.trial((0, A, FIND), (30, DISPUTE, AGAIN))
        reply = self.notes[-1]
        self.assertEqual((reply.kind, reply.reference, reply.mail_status), ("answer", "R1", "conflict"))
        self.trial((0, fake), (30, AWAY), track=False)
        self.assertTrue(all(not isinstance(n, MailMessage) for n in self.notes))

    def test_ambiguous_item_delimiters_only_escaped_in_previews(self):
        for ask in ("回查来信", "查来信 样张", "查看来信"):
            bodies = ("@我 样张西」；R1「样张北…", r"@我 样张西\u300d；R1「样张北…")
            pages = []
            for body in bodies:
                self.trial((0, ("a", 1, "@我 样张东"), ("b", 1, body), ask),
                           (5, "回查来信 R2"))
                listing, original = [m for m in self.notes if m.kind == "answer"]
                self.assertEqual(listing.text.count("「"), 2)
                self.assertEqual(listing.text.count("」"), 2)
                self.assertIn(r"\u300c", listing.text)
                self.assertIn(body, original.text)
                pages.append(listing.text)
            self.assertNotEqual(*pages)

    def test_due_mail_does_not_race_exact_read_or_delay_the_other_letter(self):
        for method in ("rule_first", "focus"):
            for extra in (0, 5, 6, 7, 9):
                with self.subTest(method=method, extra=extra):
                    self.trial((0, A, B), (20, *(["/查"] * extra), FIND), (40, AWAY), method=method)
                    # Admission is limited to eight rows per turn. Once a read
                    # is visible it also competes with an already due batch.
                    self.assertEqual([(m.label, m.at) for m in self.notes if m.kind == "push"],
                                     [("提醒", 20), ("更正", 60)])
                    self.assertEqual([(m.reference, m.kind) for m in self.notes if isinstance(m, MailMessage)],
                                     [("R2", "push"), ("R1", "answer"), ("R1", "push")])
        self.trial((0, A), (20, "回查来信"))
        self.assertEqual(sum(n.kind == "push" for n in self.notes), 1)
        # The request follows the update. The acknowledged answer actually
        # displays R2, even when the pending card began with R1's equal text.
        self.trial((0, A), (20, ("a", 2, A[2]), FIND))
        visible = [n for n in self.notes if n.kind in ("push", "answer")]
        self.assertEqual([(n.kind, n.reference) for n in visible], [("answer", "R2")])
        self.assertIn(A[2], visible[0].text)
        self.trial((0, A, FIND), (20, ("a", 2, A[2])))
        self.assertEqual([(m.kind, m.reference) for m in self.notes if isinstance(m, MailMessage)],
                         [("answer", "R1"), ("push", "R2")])
        self.trial((0, A), (20, ("b", 2, A[2]), FIND))
        self.assertEqual([m.reference for m in self.notes if m.kind == "push"], ["R1", "R2"])
        self.trial((0, A), (20, ("a", 2, A[2]), "回查来信"))
        self.assertEqual([m.reference for m in self.notes if m.kind == "push"], ["R2"])

    def test_due_invalidation_answer_does_not_block_another_correction(self):
        self.trial((0, A, B, FIND), (25, AWAY, B_GONE), (45, AGAIN))
        self.assertEqual([(n.reference, n.kind, n.at) for n in self.notes
                          if isinstance(n, MailMessage) and n.mail_status == "unavailable"],
                         [("R2", "push", 45), ("R1", "answer", 45)])
        self.trial((0, A, FIND), (25, AWAY), (45, "回查来信 R1"))
        self.assertEqual(len(self.corrections), 1)

    def test_failed_write_never_acknowledges_the_notice(self):
        for refuse in ("更正", "提醒"):
            box = Steps([(0, A), (40, AWAY)])
            app = Session(box, track_mail=True, window=20, capture=True, receiver=lambda m: m.label != refuse)
            with self.assertRaises(OSError):
                app.run(None, max_calls=0)
            self.assertEqual(len(app.writes), int(refuse == "更正"))
            self.assertEqual(list(app.state.changes.shown), ["a"] if refuse == "更正" else [])

    def test_replay_rejects_changed_tracking_or_an_invented_receipt(self):
        for option in ("yes", None, 1):
            with self.assertRaises(ValueError):
                Session(LiveInbox(), track_mail=option)
        self.trial((0, A), (32, AWAY))
        events, info = self.saved
        for option in (False, 1, "true"):
            with self.assertRaises(ValueError):
                verify(events, dict(info, track_mail=option))
        fake = deepcopy(info)
        fake["terminal"][-1]["text"] = "任务已经取消，不必办理。"
        with self.assertRaises(ValueError):
            verify(events, fake)
