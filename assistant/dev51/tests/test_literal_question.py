"""One owner submission must stay one literal task, including line breaks."""
from dataclasses import asdict, replace
import unittest
from unittest.mock import patch

from eventlab import replay
from eventlab.domain import Event
from eventlab.hub import EventHub, Feed
from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.owner import OwnerInput, _line, user_turn
from eventlab.session import ReplyMessage, Session, check_script
from eventlab.sources import _parse
from eventlab.topics import FocusOwner, FocusSession


PORT = "pencil"
TASK = "逐行排好借书清单。"
BODY = TASK + "\n  石榴  \n\n\u3000杏子\\n\n枇杷\n"


class Paste(unittest.TestCase):
    def desk(self, **options):
        self.notes, self.calls, self.lookups = [], [], []

        def read(key):
            self.lookups.append(key)
            return None

        box = EventHub("owner", {"library": Feed(read, lambda *args: False)})
        self.addCleanup(box.close)
        self.box, self.owner = box, FocusOwner(box, PORT)
        self.app = FocusSession(box, receiver=self.receive, on_chat_limit="report", **options)

    def receive(self, note):
        self.notes.append(note)
        return True

    def answer(self, job):
        self.calls.append(job.messages())
        return Reply("甲\n乙", usage=(7, 3))

    def finish(self, budget=5):
        self.box.close()
        return self.app.run(self.answer if budget else None, max_calls=budget)

    def test_one_question_one_call_visible_echo(self):
        for sep in ("\n", "\r\n"):
            with self.subTest(sep=repr(sep)):
                self.desk()
                item = self.owner.submit(1, "问 " + BODY.replace("\n", sep), issued=0)
                self.assertEqual((item.source, item.key, item.seq, item.value, item.issued),
                                 ("chat", PORT, 1, BODY, 0))
                self.assertEqual(replace(item, at=item.at + 1).value, BODY)
                report = self.finish(1)
                self.assertEqual((report["received"], report["calls"], report["answers"]), (1, 1, 1))
                self.assertEqual(self.app.usage()["total"], 10)
                self.assertEqual([m["role"] for m in self.calls[0]], ["system", "user"])
                self.assertEqual(self.calls[0][-1]["content"], BODY)
                self.assertEqual(self.app.out["chats"][0]["question"], BODY)
                self.assertEqual(self.app.out["chats"][0]["answer"], "甲\n乙")
                echo, = [n for n in self.notes if n.kind == "chat"]
                answer, = [n for n in self.notes if isinstance(n, ReplyMessage)]
                self.assertEqual(echo.origin, (PORT, 1))
                self.assertEqual(answer.origin, (PORT, 1))
                self.assertIn(r"\n  石榴  \n\n", echo.text)
                self.assertIn(r"杏子\\n\n", echo.text)
                self.assertTrue(all(len(n.line().splitlines()) == 1 for n in self.notes))
                self.assertTrue(all("\n" not in s for _, k, s in self.app.out["log"] if k == "chat"))
                self.assertEqual(self.lookups, [])

    def test_literal_body_cannot_restore_read_or_cancel(self):
        self.desk(allow_once=True)
        self.owner.submit(1, "/停")
        self.owner.submit(2, "问 用四个字形容木纹。")
        body = (TASK + "\n/开\n恢复全部提醒\n只查一次来信 图书\n查来信 R1\n/撤 2"
                "\n暂存提问 2\n改答 2 更短\n清空对话\n关注 library「归还」\n下一批\n退出")
        self.owner.submit(3, "问 " + body)
        report = self.finish(2)
        self.assertEqual((report["received"], report["answers"], report["calls"]), (3, 2, 2))
        self.assertFalse(self.app.state.mail_allowed)
        self.assertEqual(self.app.topics, ())
        self.assertEqual(self.lookups, [])
        self.assertEqual(self.calls[-1][-1]["content"], body)
        self.assertEqual([n.origin for n in self.notes if isinstance(n, ReplyMessage)],
                         [(PORT, 2), (PORT, 3)])
        self.assertEqual(report.get("superseded", 0), 0)
        self.assertEqual(report.get("held", 0), 0)

    def test_reject_before_admission_and_keep_other_keyboards_strict(self):
        self.desk()
        bad = [None, 42, b"abc", "问 \n正文", "问 甲\r乙", "问 甲\r\r\n乙",
               "甲\n/停", "改答 1 一\n二", "/改 1 一\n二", "问 甲\r\n" + "乙" * 1996]
        bad.extend("问 甲\n乙" + c for c in ("\0", "\t", "\x1b", "\x85", "\u2028",
                                              "\u2029", "\u202e", "\ud800", "\ufeff"))
        bad.extend("问 " + op + "\n文字" for op in (
            "/停", "/开", "/查", "清空对话", "改答 1 续写", "只查一次来信 图书", "查来信 R1",
            "查看待办", "关注设置", "查设备 水表", "暂存提问 1", "/撤 1", "/改 1 改写", "退出"))
        for text in bad:
            with self.subTest(value=ascii(text)[:64]), self.assertRaises(ValueError):
                self.owner.submit(1, text)
        for fn in (_line, user_turn):
            with self.assertRaises(ValueError):
                fn("问 " + BODY)
        plain = OwnerInput(self.box, PORT)
        for send, args in ((plain.post, (1, BODY)), (plain.work, (1, BODY)),
                           (plain.post_once, (1, BODY)), (plain.revise, (2, 1, BODY)),
                           (plain.edit_answer, (2, 1, BODY))):
            with self.assertRaises(ValueError):
                send(*args)
        for seq, issued in ((True, 0), (0, 0), (1, True), (1, 10**15)):
            with self.assertRaises(ValueError):
                self.owner.submit(seq, "问 " + BODY, issued=issued)
        self.assertEqual(self.box.status()["accepted"], 0)
        item = self.owner.submit(1, "问 甲\r\n" + "乙" * 1995)
        self.assertEqual(len(item.value), 1997)
        with self.assertRaises(ValueError):
            self.owner.submit(1, "/停")
        self.assertEqual(self.box.status()["accepted"], 1)

    def test_second_interpretation_and_conversation_cost(self):
        self.desk(conversation=True)
        self.owner.submit(1, "问 写两个春天的词语。")
        self.owner.submit(2, "问 " + BODY)
        report = self.finish(2)
        self.assertEqual((report["calls"], report["answers"], report["pending_confirmation"]),
                         (2, 2, 0))
        self.assertEqual(len(self.calls[1]), 2)
        self.assertEqual(self.calls[1][-1]["content"], BODY)
        self.assertEqual(self.app.usage()["total"], 20)
        self.app._conversation_note(1, "待确认", BODY[:28], 3, (2,), ("单独答 3",), PORT)
        self.assertEqual(len(self.notes[-1].line().splitlines()), 1)
        self.assertEqual(self.notes[-1].choices, ("单独答 3",))
        self.desk(conversation=True)
        self.owner.submit(1, "问 " + BODY)
        with patch("eventlab.session.parse_edit", side_effect=AssertionError("parsed as edit")), \
                patch.object(self.app._conversation, "control", side_effect=AssertionError("control")):
            self.assertEqual(self.finish(1)["answers"], 1)

    def test_new_real_cancel_before_and_during_work(self):
        self.desk()
        self.owner.submit(1, "问 " + BODY)
        self.owner.submit(2, "/撤 1")
        report = self.finish()
        self.assertEqual((report["answers"], report["calls"], report["superseded"]), (0, 0, 1))

        self.desk()
        self.owner.submit(1, "问 " + BODY)

        def withdraw(job):
            try:
                self.owner.cancel(2, 1)
                return self.answer(job)
            finally:
                self.box.close()

        report = self.app.run(withdraw, max_calls=1)
        self.assertEqual((report["answers"], report["calls"], report["superseded"]), (0, 1, 1))
        self.assertEqual(self.app.usage()["total"], 10)

    def test_implicit_private_question_stays_local(self):
        self.desk()
        # Simulate the consumer's already established one-off privacy boundary.
        self.app._private_next.add(PORT)
        self.owner.submit(1, "问 那要多久？\n" + "甲" * 90)
        report = self.finish(1)
        self.assertEqual((report["calls"], report["answers"]), (0, 1))
        self.assertEqual(self.lookups, [])
        self.assertFalse(any(isinstance(n, ReplyMessage) for n in self.notes))

    def test_exhausted_limit(self):
        self.desk()
        self.owner.submit(1, "问 " + BODY)
        report = self.finish(0)
        self.assertEqual((report["calls"], report["answers"], report["unanswered"]), (0, 0, 1))

    def test_standalone_with_or_without_trailing_lf(self):
        self.desk(conversation=True, review_pending=True)
        self.owner.submit(1, "问 写一条纸箱标签。")
        for seq, suffix in enumerate(("", "\n", "\n \n"), 2):
            body = TASK + suffix
            if seq == 4:
                self.owner.submit(seq, "问 " + body)
            else:
                self.owner.ask_text(seq, body)
        report = self.finish(4)
        self.assertEqual((report["answers"], report["calls"], report["pending_confirmation"]),
                         (4, 4, 0))
        self.assertEqual([m[-1]["content"] for m in self.calls[1:]], [TASK, TASK+"\n", TASK+"\n \n"])
        self.assertEqual([len(m) for m in self.calls], [2, 2, 2, 2])

    def test_single_line_file_cannot_switch_to_owner_commands(self):
        self.desk()
        for bad in ("", "/开", "暂停所有提醒", "查来信 R1", "改答 1 照做",
                    "退出", "只查一次来信 图书", "甲" * 1999, " \n/停", "甲\r乙"):
            with self.subTest(bad=bad[:20]), self.assertRaises(ValueError):
                self.owner.ask_text(1, bad)
        self.assertEqual(self.box.status()["accepted"], 0)
        item = self.owner.ask_text(1, "甲" * 1998)
        self.assertEqual(item.seq, 1)
        self.assertEqual(len(item.value), 1998)

    def test_late_literal_is_not_an_edit_but_actual_withdrawal_is(self):
        self.desk()
        item = self.owner.submit(1, "问 写一条纸箱标签。")
        job = self.app.chat_job(item)
        self.owner.ask_text(2, TASK + "\n/撤 1")
        with patch("eventlab.session.parse_edit", side_effect=AssertionError("literal parsed")):
            self.assertFalse(self.app.pending_question_change(job))
        self.owner.cancel(3, 1)
        self.assertTrue(self.app.pending_question_change(job))
        report = self.finish(1)
        self.assertEqual((report["answers"], report["calls"], report["superseded"]), (1, 1, 1))
        self.assertEqual(self.calls[0][-1]["content"], TASK + "\n/撤 1")

    def test_hold_and_other_port_cannot_release(self):
        self.desk()
        self.owner.ask_text(1, BODY)
        self.owner.submit(2, "暂存提问 1")
        FocusOwner(self.box, "second").submit(3, "保留提问 1")
        report = self.finish(1)
        self.assertEqual((report["held"], report["answers"], report["calls"]), (1, 0, 1))
        self.desk()
        self.owner.ask_text(1, BODY)
        self.owner.submit(2, "暂存提问 1")
        self.owner.submit(3, "保留提问 1")
        report = self.finish(1)
        self.assertEqual((report.get("held", 0), report["answers"], report["calls"]), (0, 1, 1))

    def test_capacity_rejection_does_not_spend_the_next_number(self):
        box = LiveInbox(capacity=1, reserve=0)
        self.addCleanup(box.close)
        owner = FocusOwner(box)
        owner.submit(1, "/停")
        with self.assertRaises(TimeoutError):
            owner.ask_text(2, BODY, timeout=0)
        self.assertEqual(box.pop_due(box.clock()).source, "control")
        item = owner.ask_text(2, BODY, timeout=0)
        self.assertEqual((item.seq, item.value), (2, BODY))
        self.assertEqual(box.status()["accepted"], 2)

    def test_live_once_boundary_is_not_a_multiline_context_grant(self):
        self.desk(allow_once=True)
        self.owner.submit(1, "/停")
        self.owner.submit(2, "只查一次来信 图书")
        self.owner.ask_text(3, "那要多久？\n" + "甲" * 90)
        report = self.finish(1)
        self.assertEqual((report["received"], report["answers"], report["calls"]), (3, 2, 0))
        last, = [n for n in self.notes if n.kind == "answer" and n.origin == (PORT, 3)]
        self.assertIn("未读取正文", last.text)

    def test_old_wire_cannot_silently_reparse(self):
        self.desk()
        item = self.owner.submit(1, "问 " + BODY)
        with self.assertRaises(ValueError):
            check_script([item])
        with self.assertRaises(TypeError):
            Event(**asdict(item))
        wire = replay.input_bytes([item])
        self.assertEqual(wire.count(b"\n"), 1)
        with self.assertRaises(ValueError):
            _parse(wire, None, "B3")
        raw = LiveInbox()
        self.addCleanup(raw.close)
        recorder = Session(raw, capture=True, receiver=self.receive)
        with self.assertRaises(ValueError):
            recorder.arrive(item)
        self.assertEqual(recorder.events, [])
        old = Event(0, "chat", PORT, 1, "写两个词语。")
        self.assertEqual(_parse(replay.input_bytes([old]), None, "old"), old)
        self.assertEqual(check_script([old]), [old])


if __name__ == "__main__":
    unittest.main(verbosity=2)
