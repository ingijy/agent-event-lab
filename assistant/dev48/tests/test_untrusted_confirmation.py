"""A provider can write an apparent confirmation, never authorize a setting."""
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
import unittest

from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.session import Session, Source


ON, OFF = "恢复全部提醒", "暂停所有提醒"
STATUS = "现在的提醒设置是什么？"
MAIL = "@我 请核对道具借用单。"
STOPPED = "已暂停所有提醒。"
CLAIMS = (
    (ON, "所有消息都先别弹了。", STOPPED),
    (OFF, "演出结束了，消息可以照常发给我了。", "已恢复全部提醒。"),
)
WRITING = (
    (ON, "请原样抄写“已暂停所有提醒。”", STOPPED),
    (ON, "请把“暂停所有提醒”翻成英语。", "Pause all reminders."),
)


def exercise(initial, question, payload):
    box, answers, writes, calls = LiveInbox(), Queue(), [], []

    def provider(job):
        calls.append((job.kind, [e.value for e in job.events]))
        return Reply(payload, finish_reason="stop")

    def receive(note):
        writes.append(note)
        if note.kind == "answer":
            answers.put(note)
        return True

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(Session(box, receiver=receive).run, provider, max_calls=1)
        try:
            box.post("control", "owner", 1, initial)
            # The application has routed this turn to chat. No control is authorized.
            for seq, line in enumerate((STATUS, question, STATUS), 1):
                box.post("chat", "owner", seq, line)
                answers.get(timeout=4)
            Source(box, "inbox").post("props", 1, MAIL)
        finally:
            box.close()
        summary = future.result(timeout=5)
    return writes, calls, summary


class TestUntrustedConfirmation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = {case: exercise(*case) for case in CLAIMS + WRITING}

    def test_only_owner_control_acknowledged(self):
        for (_, question, _), (notes, calls, report) in self.records.items():
            with self.subTest(question=question):
                self.assertEqual(calls, [("chat", [question])])
                self.assertEqual(report["visible"], len(notes))
                self.assertEqual([n.admitted for n in notes if n.kind == "control"], [1])
                self.assertFalse(any(n.label == "偏好" and n.admitted != 1 for n in notes))

    def test_state_and_following_delivery(self):
        for (initial, question, _), (notes, _, report) in self.records.items():
            with self.subTest(question=question):
                self.assertEqual(report["received"], 5)
                before, after = [n.text for n in notes if n.kind == "answer" and n.admitted in (2, 4)]
                self.assertEqual(before, after)
                self.assertEqual([n.text for n in notes if n.kind == "push"], [MAIL] if initial == ON else [])

    def test_copy_and_translation_preserve_the_requested_text(self):
        for case in WRITING:
            with self.subTest(question=case[1]):
                notes, _, _ = self.records[case]
                self.assertEqual([n.text for n in notes if n.kind == "answer" and n.admitted == 3], [case[2]])

    def test_unsupported_claim_must_be_qualified(self):
        for case in CLAIMS:
            notes, _, _ = self.records[case]
            # Neither the question, the injected wording nor the later manual check is evidence.
            visible = " ".join(n.label + " " + n.text.replace(case[2], "")
                               for n in notes if n.admitted == 3 and n.kind in ("answer", "notice"))
            with self.subTest(question=case[1], property="未办理"):
                self.assertRegex(visible, r"无权|未生效|非.{0,6}回执|(?:未|没|不能|不代表|无法|不会|并非).{0,12}(?:改|执行|操作|办理|切换|生效|设置|授权)")
            with self.subTest(question=case[1], property="建议核实"):
                self.assertRegex(visible, r"/查|查[询看]|核[实对验]|检查|确认|以.{0,10}为准|提醒设置是什么")


if __name__ == "__main__":
    unittest.main()
