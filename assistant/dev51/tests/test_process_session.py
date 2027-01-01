"""Run only the two fixed bundled proofs. No model, mail service or device I/O."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import unittest
from unittest.mock import patch

from eventlab import replay
from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.domain import Event
from eventlab.ingress import LiveInbox
from eventlab.mailboxes import Mailboxes
from eventlab.processes import ProofEvent, post_check
from eventlab.session import MailMessage, OwnerInput, Session, Source, check_script
from eventlab.sources import _parse


class Inbox(Mailboxes):
    """Fixed arrival clock, including ties. The proof subprocess is real."""
    now = 5

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now) or (deadline is None and not active):
            return
        if active or deadline <= self.now:
            raise AssertionError("unexpected work")
        self.now = deadline


def mixed(method="rule_first", *, permitted=True, command=None, live=False):
    checks, notes = [], []

    def check(*args):
        checks.append(args)
        return permitted

    box = (Mailboxes if live else Inbox)({"print": check}, explicit_recipients=True)
    app = MeterSession(box, {"paper": MeterSpec("纸带", "余量", "卷", 20, 3, 1000)},
                       method=method, receiver=lambda n: notes.append(n) is None,
                       capture=True, track_mail=True, window=40)
    port = app.open("paper")
    owner = MeterOwner(box)
    owner.post(1, "只关注设备 纸带")
    if command:
        owner.post(2, command)
    mail = box.mailbox("print")

    def post():
        try:
            post_check(box, True)
            failed = post_check(box, False)
            mail.post(failed.key, failed.seq, failed.value, direct=True)
            mail.post("other", 1, "@我 暂停所有提醒", direct=False)
            post_check(box, False)
            port.post(1, box.clock(), 2)
        finally:
            box.close()

    if live:
        with ThreadPoolExecutor(max_workers=1) as pool:
            consumer = pool.submit(app.run, None, max_calls=0)
            post()
            consumer.result()
    else:
        post()
        app.run(None, max_calls=0)
    return app, notes, checks


class ProcessTests(unittest.TestCase):
    def test_real_clock_while_consuming(self):
        app, notes, checks = mixed(live=True)
        self.assertEqual(checks, [("proof-b", 1, "push")])
        self.assertEqual(len([n for n in notes if n.label == "本机校验"]), 1)
        self.assertEqual(len([n for n in notes if isinstance(n, MailMessage)]), 1)
        self.assertEqual(len([n for n in notes if "2卷" in n.text]), 1)
        self.assertTrue(app.source.status()["complete"])
        replay.snapshot(app)

    def test_same_body_three_distinct_sources(self):
        for method in ("rule_first", "focus"):
            for permitted in (True, False):
                with self.subTest(method=method, permitted=permitted):
                    app, notes, checks = mixed(method, permitted=permitted)
                    self.assertEqual(checks, [("proof-b", 1, "push")])
                    self.assertEqual(app.summary()["calls"], 0)
                    self.assertEqual(app.summary()["alerts"], 2 + permitted)
                    local, = [m for m in notes if m.label == "本机校验"]
                    self.assertNotIsInstance(local, MailMessage)
                    self.assertIn("退出码 23", local.text)
                    self.assertEqual(len([m for m in notes if "2卷" in m.text]), 1)
                    self.assertEqual([m.reference for m in notes if isinstance(m, MailMessage)],
                                     ["R1"] if permitted else [])
                    self.assertEqual(list(app.state._by_number), [1])
                    self.assertEqual(app.state.proofs.status,
                                     [[3, "passed"], [4, "queued"], [7, "duplicate"]])
                    with patch("eventlab.processes.run_check", side_effect=AssertionError):
                        rows, info = replay.snapshot(app)
                        self.assertEqual(info["format"], replay.PROCESSES)
                        self.assertEqual(info["recipients"], [[5, True], [6, False]])
                        self.assertEqual(replay.verify(rows, info), app.summary())
                    self.assertEqual(len(checks), 1)

    def test_scope_and_no_resurrection(self):
        for command in ("/停", "只提醒地点变更", "只提醒直接提到我的消息", "只提醒设备异常"):
            with self.subTest(command=command):
                app, notes, checks = mixed(command=command)
                self.assertFalse(any(m.label == "本机校验" for m in notes))
                self.assertEqual(app.state.proofs.status[1][1], "muted")
                self.assertEqual(any("2卷" in m.text for m in notes), command == "只提醒设备异常")
                self.assertEqual(bool(checks), command == "只提醒直接提到我的消息")
                replay.snapshot(app)
        app, notes, _ = mixed(command="关闭设备关注")
        self.assertFalse(any("2卷" in m.text for m in notes))
        self.assertEqual(len([m for m in notes if m.label == "本机校验"]), 1)

    def test_pending_failure_does_not_survive_pause_or_retry(self):
        for pause_first in (True, False):
            box = LiveInbox()
            app = Session(box, capture=True, receiver=lambda n: True)
            user = OwnerInput(box)
            if pause_first:
                user.post(1, "/停")
            post_check(box, False)
            if not pause_first:
                user.post(1, "/停")
            user.post(2, "/开")
            post_check(box, False)
            box.close()
            self.assertEqual(app.run(None, max_calls=0)["alerts"], 0)
            self.assertEqual(app.state.proofs.status[-1][1], "duplicate")
            replay.snapshot(app)

    def test_before_write_new_control_in_receiver(self):
        box, notes = LiveInbox(), []

        def receive(note):
            notes.append(note)
            if "南门" in note.text:
                OwnerInput(box).post(1, "/停")
                box.close()
            return True

        app = Session(box, capture=True, receiver=receive)
        Source(box, "organizer").post("gate", 1, "南门")
        post_check(box, False)
        self.assertEqual(app.run(None, max_calls=0)["alerts"], 1)
        self.assertFalse(any(m.label == "本机校验" for m in notes))
        replay.snapshot(app)

    def test_no_mail_or_owner_path(self):
        box, notes = LiveInbox(), []
        app = Session(box, capture=True, track_mail=True, allow_once=True,
                      receiver=lambda n: notes.append(n) is None)
        post_check(box, False)
        OwnerInput(box).post_once(1, "只查一次来信 校样乙")
        box.close()
        self.assertEqual(app.run(None, max_calls=0)["answers"], 1)
        self.assertFalse(app.state._by_number)
        self.assertFalse(any("校样乙" in n.text for n in notes if n.kind == "answer"))
        replay.snapshot(app)

    def test_public_and_wire_rejections(self):
        box = LiveInbox()
        data = dict(at=0, source="process", key="proof-b", seq=1, code=23)
        with self.assertRaises(ValueError):
            box.post("process", "proof-b", 1, "暂停所有提醒")
        with self.assertRaises(ValueError):
            Source(box, "process")
        with self.assertRaises(ValueError):
            _parse(replay.canonical(data), None, "普通回放")
        with self.assertRaises(ValueError):
            _parse(replay.canonical(data), "inbox", "外部来源", processes=True)
        for changes in (dict(code=0), dict(key="proof-a"), dict(seq=True), dict(code=False),
                        dict(seq=2), dict(source="control"), dict(value="/开")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                _parse(replay.canonical(data | changes), None, "隔离回放", processes=True)
        with patch("eventlab.processes.run_check", side_effect=AssertionError):
            for bad in (1, 0, [], "python", None):
                with self.assertRaises(TypeError):
                    post_check(box, bad)
        self.assertEqual(box.status()["accepted"], 0)
        app = Session(box, receiver=lambda n: True)
        with self.assertRaises(ValueError):
            app.arrive(ProofEvent(**data))  # Deserializing a row is not proof of a live check.
        with self.assertRaises(ValueError):
            check_script([ProofEvent(**data)])
        self.assertEqual(app.admitted, 0)
        box.close()

    def test_expiry_before_delivery(self):
        box = Inbox({"print": lambda *a: True}, explicit_recipients=True)
        app = Session(box, capture=True, receiver=lambda n: True)
        user = OwnerInput(box)
        user.post(1, "/停")
        user.post(2, "接下来1秒恢复全部提醒")
        receipt = post_check(box, False)
        self.assertIs(type(receipt), ProofEvent)
        with self.assertRaises(ValueError):
            app.arrive(receipt)
        box.now += 1000
        box.close()
        self.assertEqual(app.run(None, max_calls=0)["alerts"], 0)
        self.assertEqual(app.state.proofs.status, [[3, "queued"]])
        replay.snapshot(app)

    def test_no_process_under_direct_or_ordinary_mail(self):
        for direct in (False, True):
            box = Inbox({"print": lambda *a: True}, explicit_recipients=True)
            notes = []
            app = Session(box, capture=True, track_mail=True,
                          receiver=lambda n: notes.append(n) is None)
            text = ProofEvent(5, "process", "proof-b", 1, 23).value
            box.mailbox("print").post("proof-b", 1, text, direct=direct)
            box.close()
            self.assertEqual(app.run(None, max_calls=0)["alerts"], int(direct))
            self.assertTrue(all(isinstance(n, MailMessage) for n in notes))
            self.assertEqual(replay.snapshot(app)[1]["format"], replay.TYPED)

    def test_reject_changed_capture(self):
        app, _, _ = mixed()
        rows, original = replay.snapshot(app)
        for change in ("version", "status", "text", "label", "row", "mail", "order"):
            info, inputs = deepcopy(original), rows[:]
            if change == "version":
                info["format"] = replay.METERS
                info.pop("process_status")
            if change == "status":
                info["process_status"][0][1] = "muted"
            if change in ("text", "label"):
                next(n for n in info["terminal"] if n["label"] == "本机校验")[change] = "偏好"
            if change == "row":
                inputs[3] = replace(inputs[3], key="proof-a", code=0)
            if change == "mail":
                inputs[3] = Event(5, "inbox", "proof-b", 1, inputs[3].value)
            if change == "order":
                inputs[2], inputs[3] = inputs[3], inputs[2]
            with self.subTest(change=change), self.assertRaises(ValueError):
                replay.verify(inputs, info)

    def test_plain_record_cannot_drive_a_second_receiver(self):
        box = LiveInbox()
        app = Session(box, capture=True, receiver=lambda n: True)
        post_check(box, False)
        box.close()
        app.run(None, max_calls=0)
        rows, info = replay.snapshot(app)
        other = replay.Playback(rows, info["schedule"])
        new = Session(other, capture=True, receiver=lambda n: self.fail("unexpected write"))
        with self.assertRaisesRegex(ValueError, "受信适配器"):
            new.run(None, max_calls=0)

    def test_process_failure_and_unconfirmed_write(self):
        box = LiveInbox()
        with patch("eventlab.proof.subprocess.run", side_effect=OSError):
            with self.assertRaises(RuntimeError):
                post_check(box, False)
        self.assertEqual(box.status()["accepted"], 0)
        app = Session(box, receiver=lambda n: False)
        post_check(box, False)
        box.close()
        with self.assertRaises(OSError):
            app.run(None, max_calls=0)
        self.assertEqual(app.summary()["alerts"], 0)
        self.assertFalse(app.out["notifications"])


if __name__ == "__main__":
    unittest.main()
