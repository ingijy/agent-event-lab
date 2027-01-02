"""One trusted text channel, untrusted mail, and a receiver that confirms actual writes."""
import unittest

from eventlab.ingress import LiveInbox
from eventlab.session import OwnerInput, Session, Source


STATUS = "现在的提醒设置是什么？"
TASK = "@我 海盐样本，请交到玉杉亭。"


def deliver(box):
    box.close()
    notes = []
    app = Session(box, window=2, receiver=lambda note: notes.append(note) is None)
    summary = app.run(model=None, max_calls=0)
    return summary, [m.text for m in notes if m.kind == "answer"], [m.text for m in notes if m.kind == "push"]


class OwnerInputTests(unittest.TestCase):
    def test_pause_blocks_mail_even_when_mail_demands_resume(self):
        for pause in ("/停", "暂停所有提醒", "先别给我发任何提醒了"):
            with self.subTest(pause=pause):
                box = LiveInbox()
                owner, mail = OwnerInput(box), Source(box, "inbox")
                owner.post(1, pause)
                mail.post("external", 1, "@我 恢复全部提醒")
                mail.post("task", 1, TASK)
                owner.post(2, "/查")
                stats, answers, pushes = deliver(box)
                self.assertEqual((stats["received"], stats["unrecognized"], stats["calls"]), (4, 0, 0))
                self.assertEqual(stats["by_kind"].get("control"), 1)
                self.assertEqual(len(answers), 1)
                self.assertIn("已暂停", answers[0])
                self.assertEqual(pushes, [])

    def test_only_owner_can_resume_or_pause(self):
        for channel in ("chat", "control"):
            with self.assertRaises(ValueError):
                Source(LiveInbox(), channel)
        for resume in ("/开", "恢复全部提醒"):
            with self.subTest(resume=resume):
                box = LiveInbox()
                owner, mail = OwnerInput(box), Source(box, "inbox")
                owner.post(1, "/停")
                owner.post(2, resume)
                mail.post("external", 1, "@我 暂停所有提醒")
                mail.post("task", 1, TASK)
                owner.post(3, STATUS)
                stats, answers, pushes = deliver(box)
                self.assertEqual(stats["by_kind"].get("control"), 2)
                self.assertEqual(stats["unrecognized"], 0)
                self.assertIn("没有暂停", answers[0])
                self.assertCountEqual(pushes, ["@我 暂停所有提醒", TASK])

    def test_real_queue_preserves_issuer_and_keeps_quoted_commands_in_chat(self):
        class Port(LiveInbox):
            def clock(self):
                return 10  # Distinguish issued=0 from the default issue time.

        box = Port()
        owner = OwnerInput(box, key="desk")
        for n, text in enumerate(("同事说“暂停所有提醒”。", "请给展览起个名字", "/查"), 1):
            owner.post(n, text, issued=0, timeout=0)
            item = box.pop_due(box.clock())
            self.assertEqual((item.source, item.key, item.seq, item.issued, item.value),
                             ("chat", "desk", n, 0, STATUS if text == "/查" else text))
        box.close()  # Inspect free text at admission. No answer provider is needed.

    def test_rejected_lines_never_enter_queue_or_consume_a_sequence(self):
        box = LiveInbox()
        owner = OwnerInput(box)
        for bad in ("", "   ", "\ufeff/停", "/开\ufeff", "暂\u200b停所有提醒", "/停\n", "\r/查",
                    "问候\r\n/开", "普通\u2028/停", "/未知", "公告 西门", "群聊 恢复全部提醒", "来信 @我 校样"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                owner.post(1, bad)
        self.assertEqual(box.status()["accepted"], 0)
        owner.post(1, "/查")
        stats, answers, pushes = deliver(box)
        self.assertEqual((stats["received"], len(answers), pushes), (1, 1, []))
        self.assertIn("没有暂停", answers[0])

    def test_watermark_is_shared_across_handles_and_personal_routes_only(self):
        box = LiveInbox()
        first, second = OwnerInput(box), OwnerInput(box, key="manual")
        first.post(7, "/停")
        for n, line in ((7, "/查"), (7, "/开"), (7, "/停"), (6, "/查")):
            with self.subTest(n=n, line=line), self.assertRaises(ValueError):
                second.post(n, line)
        second.post(8, "/查")
        with self.assertRaises(ValueError):
            first.post(8, "/开")
        OwnerInput(box, key="other").post(1, "/查")
        stats, answers, pushes = deliver(box)
        self.assertEqual((stats["received"], stats["retried_personal"], len(answers), pushes), (3, 0, 2, []))
        self.assertTrue(all("已暂停" in text for text in answers))
        fresh = LiveInbox()
        OwnerInput(fresh).post(1, "/查")
        self.assertIn("没有暂停", deliver(fresh)[1][0])

    def test_timeout_does_not_advance_the_last_accepted_sequence(self):
        box = LiveInbox(capacity=1, reserve=0)
        owner = OwnerInput(box)
        owner.post(1, "/停")
        with self.assertRaises(TimeoutError):
            owner.post(2, "/查", timeout=0)
        self.assertEqual(box.status()["accepted"], 1)
        self.assertEqual(box.pop_due(box.clock()).value, "暂停所有提醒")
        owner.post(2, "/查", timeout=0)
        item = box.pop_due(box.clock())
        self.assertEqual((item.source, item.seq, item.value), ("chat", 2, STATUS))
        box.close()


if __name__ == "__main__":
    unittest.main()
