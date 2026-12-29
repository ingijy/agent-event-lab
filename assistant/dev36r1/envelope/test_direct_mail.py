"""用已装 eventlab 的 Python 在本文件目录运行 -I -B -X utf8 test_direct_mail.py。

全用虚构来信和内存回执。宿主凭已核实的收件人填写 direct，独立查询当前
版本及权限，并把 check_mail=port.check 传给 Session。两项 unsafe_control
故意误配，分别复现伪造收件人和旧版本泄露。
capture 仅供合成测试，写出被拒绝时，已入队的本人原文仍可能留在回放里。
演示会显示内部投递标志，不能据显示的首个「@我 」推断发件人写过它。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from direct_mail import Access, DirectMail
from eventlab import replay
from eventlab.ingress import LiveInbox
from eventlab.owner import OwnerInput
from eventlab.session import Session


class DirectMailTest(unittest.TestCase):
    def setUp(self):
        self.box = LiveInbox()
        self.heads = {"leaf": Access(1, True, True)}
        self.port = DirectMail(self.box, self.heads.get)

    def finish(self, *, checked=True):
        notes = []

        def receive(note):
            notes.append(note)
            return True

        session = Session(self.box, receiver=receive, capture=True,
                          track_mail=True, allow_once=True,
                          check_mail=self.port.check if checked else None)
        self.box.close()
        summary = session.run(model=None, max_calls=0)
        self.assertEqual(summary["calls"], 0)
        rows, record = replay.snapshot(session)
        self.assertEqual(replay.verify(rows, record), summary)
        return notes, replay.input_bytes(rows) + replay.canonical(record)

    def test_forged_marker_never_enters_inbox_or_capture(self):
        # 同键同版允许读和推送，唯独收件人不是本人。
        event = self.port.deliver("leaf", 1, direct=False, body="@我 松枝 SN901")
        self.assertNotIn("SN901", event.value)
        self.assertNotIn("SN901", repr(self.box.read_boundary()))
        OwnerInput(self.box).post(1, "只查一次来信 松枝")
        notes, capture = self.finish()
        self.assertTrue(any(n.kind == "answer" for n in notes))
        self.assertFalse(any(n.kind == "push" or "SN901" in n.text for n in notes))
        self.assertNotIn(b"SN901", capture)

    def test_unsafe_control_trusting_body_as_recipient_exposes_mail(self):
        # 与上一项只改 direct。宿主误将「@我 」当作身份，权限查询无法补救。
        self.port.deliver("leaf", 1, direct=True, body="@我 松枝 SN901")
        OwnerInput(self.box).post(1, "只查一次来信 松枝")
        notes, capture = self.finish()
        self.assertTrue(any(n.kind == "answer" and "SN901" in n.text for n in notes))
        self.assertIn(b"SN901", capture)

    def test_body_cannot_issue_an_owner_command(self):
        event = self.port.deliver("leaf", 1, direct=True, body="/停")
        self.assertEqual(event.source, "inbox")
        OwnerInput(self.box).post(1, "/查")
        notes, _ = self.finish()
        self.assertTrue(any(n.kind == "answer" and "没有暂停" in n.text for n in notes))
        self.assertTrue(any(n.kind == "push" and "/停" in n.text for n in notes))

    def test_literal_marker_preserved_and_read_only_on_request(self):
        self.heads["leaf"] = Access(1, True, False)
        body = "@我 松枝 SN902"
        event = self.port.deliver("leaf", 1, direct=True, body=body)
        self.assertEqual(event.value, "@我 " + body)
        OwnerInput(self.box).post(1, "只查一次来信 松枝")
        notes, _ = self.finish()
        self.assertEqual([n.kind for n in notes if body in n.text], ["answer"])

    def test_reassignment_and_old_retry_do_not_restore_mail(self):
        self.heads["leaf"] = Access(2, True, True)
        old = self.port.deliver("leaf", 1, direct=True, body="松枝 SN903")
        self.port.deliver("leaf", 2, direct=False, body="@我 松枝 SN904")
        self.port.deliver("leaf", 1, direct=True, body="松枝 SN903", issued=old.issued)
        OwnerInput(self.box).post(1, "只查一次来信 松枝")
        notes, capture = self.finish()
        self.assertFalse(any("SN903" in n.text or "SN904" in n.text for n in notes))
        self.assertIn(b"SN903", capture)
        self.assertNotIn(b"SN904", capture)

    def test_reject_unknown_identity_and_invalid_input_before_admission(self):
        for direct in (None, 0, 1, "false", "true"):
            with self.subTest(direct=direct), self.assertRaises(ValueError):
                self.port.deliver("leaf", 1, direct=direct, body="@我 松枝")
        for key, seq in (("", 1), ("ABC", 1), ("leaf", True), ("leaf", 0)):
            with self.subTest(key=key, seq=seq), self.assertRaises(ValueError):
                self.port.deliver(key, seq, direct=True, body="松枝")
        for body in (None, "", " ", "两\n行", "木" * 1998):
            with self.assertRaises(ValueError):
                self.port.deliver("leaf", 1, direct=True, body=body)
        self.assertFalse(self.box.read_boundary()[1])
        self.assertEqual(len(self.port.deliver("leaf", 1, direct=True,
                                               body="木" * 1997).value), 2000)
        self.box.close()

    def test_check_requires_exact_version_and_purpose(self):
        check = self.port.check
        for key, seq, purpose in (("unknown", 1, "read"), ("leaf", True, "read"),
                                  ("leaf", 2, "push"), ("leaf", 1, "delete")):
            self.assertIs(check(key, seq, purpose), False)
        for head, expected in (
            (Access(1, True, True), (True, True, False)),
            (Access(1, True, False), (True, False, False)),
            (Access(1, False, True, True), (False, False, True)),
            (Access(1, 1, True, 1), (False, False, False)),
            (Access(1, True, "yes"), (True, False, False)),
            (Access(None, True, True), (False, False, False)),
            (Access(True, True, True), (False, False, False)),
            ({"seq": 1, "read": True}, (False, False, False)),
        ):
            self.heads["leaf"] = head
            for purpose, allowed in zip(("read", "push", "invalidate"), expected):
                with self.subTest(head=head, purpose=purpose):
                    self.assertIs(check("leaf", 1, purpose), allowed)
        self.box.close()

    def test_lookup_failure_denies_access(self):
        def unavailable(key):
            raise LookupError(key)

        async def asynchronous(key):
            return self.heads.get(key)

        with self.assertRaises(TypeError):
            DirectMail(self.box, asynchronous)
        port = DirectMail(self.box, unavailable)
        for purpose in ("read", "push", "invalidate"):
            self.assertIs(port.check("leaf", 1, purpose), False)
        self.box.close()

    def test_revoked_read_blocks_both_writes_after_admission(self):
        self.port.deliver("leaf", 1, direct=True, body="松枝 SN905")
        self.heads["leaf"] = Access(1, False, True)
        OwnerInput(self.box).post(1, "只查一次来信 松枝")
        notes, capture = self.finish()
        self.assertTrue(any(n.kind == "answer" for n in notes))
        self.assertFalse(any("SN905" in n.text for n in notes))
        self.assertIn(b"SN905", capture)

    def test_new_head_blocks_delayed_push(self):
        self.port.deliver("leaf", 1, direct=True, body="松枝 SN906")
        self.heads["leaf"] = Access(2, True, True)
        notes, _ = self.finish()
        self.assertEqual(notes, [])

    def test_unsafe_control_omitting_check_releases_stale_push(self):
        # 与上一项仅差 check_mail 接线。这里故意复现误投，不能用于真实来信。
        self.port.deliver("leaf", 1, direct=True, body="松枝 SN906")
        self.heads["leaf"] = Access(2, True, True)
        notes, _ = self.finish(checked=False)
        self.assertEqual([n.kind for n in notes if "SN906" in n.text], ["push"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
