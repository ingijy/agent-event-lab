"""Keep originals intact at the host boundary, including literal @我 strings."""
from dataclasses import asdict, replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eventlab.session import LiveInbox, LocalMailMessage, MailMessage, Message, OwnerInput
from literal_cases import CASES, check_note
from personal import Access, PersonalInbox, present
from view import trial

HEAD = dict(head="folio", seq=43, read=True, push=True, invalidate=False)


class Literal(unittest.TestCase):
    def test_all_six_paths(self):
        for method in ("rule_first", "focus"):
            count = 0
            for body, term in CASES:
                ordinary = "查来信 " + term
                # The quoted form treats even a full command as a literal.
                quoted = f"请只查一次含有“{term}”的那封邮件的原文。"
                for op in ([], [ordinary], ["只查一次来信 " + term], ["回查来信 R1"],
                           ["查看来信 1"], [ordinary, "刚才那封有更新吗？"], [quoted]):
                    steps = [[HEAD, ["folio", 43, True, body], *op[:1]]]
                    if len(op) == 2:
                        steps.append([op[1]])
                    with self.subTest(policy=method, query=op, keyword=term):
                        raw, _ = trial(dict(id="literal", steps=steps), method)
                        deliveries = [n for n in raw["notes"] if n["kind"] != "chat"]
                        if op == ["只查一次来信 暂停所有提醒"]:
                            # dev15 expected an answer. The new shortcut refuses
                            # a second apparent command. A normal unmuted push
                            # cannot stand in for the missing original answer.
                            self.assertEqual([n["kind"] for n in deliveries], ["answer", "push"])
                            self.assertIn("未读取正文", deliveries[0]["text"])
                            self.assertNotIn(body, deliveries[0]["text"])
                            check_note(MailMessage(**deliveries[1]), body, kind="push")
                            count += 1
                            continue
                        self.assertEqual(len(deliveries), max(1,len(op)))
                        for sequence, n in enumerate(deliveries, 1):
                            if op:
                                self.assertEqual((n["owner_key"], n["input_seq"]), ("manual", sequence))
                                check_note(LocalMailMessage(**n), body, kind="answer")
                            else:
                                check_note(MailMessage(**n), body, kind="push")
                        count += 1
            self.assertEqual(count, 77)

    def test_rejected_write_is_not_confirmed(self):
        box = LiveInbox()
        refused = []
        inbox = PersonalInbox(box, lambda key: Access(5, True, True),
                              receiver=lambda note: refused.append(note) is not None, window=1)
        inbox.deliver("cord", 5, direct=True, body="@我 伞绳已到")
        box.close()
        with self.assertRaises(OSError):
            inbox.run()
        self.assertEqual(1, len(refused))
        self.assertEqual("来信 R1 · @我 伞绳已到", refused[0].text)

    def test_no_untyped_edits(self):
        line = Message(0, "push", "提醒", "来信 R7 · @我 茶叶", 1)
        self.assertIs(present(line), line)
        change = MailMessage(**asdict(line), reference="R7", mail_status="unavailable")
        self.assertIs(present(change), change)
        for ref, text in (("R8", line.text), ("R7", "来信 R7 · 茶叶"),
                          ("R7", "来信 R7 · 样品含 @我 提示")):
            with self.assertRaises(ValueError):
                present(replace(change, mail_status="current", reference=ref, text=text))

    def test_no_silent_enablement_or_follow_up(self):
        for enabled in (False, True):
            box, lines = LiveInbox(), []
            port = PersonalInbox(box, lambda k: Access(9, True, True), allow_once=enabled,
                                 receiver=lambda note: lines.append(note) is None, capture=True)
            owner = OwnerInput(box)
            owner.post(1, "/停")
            port.deliver("stamp", 9, direct=True, body="按原样保留印章")
            owner.post(2, "只查一次来信 印章")
            owner.post(3, "查来信 印章")
            owner.post(4, "/查")
            box.close()
            stats = port.run()
            self.assertEqual((0, 3), (stats["alerts"],stats["answers"]))
            self.assertEqual(int(enabled), sum("按原样保留" in n.text for n in lines))
            self.assertIn("已暂停", lines[-1].text)
            self.assertEqual([[ "stamp",9,"read",True ]] if enabled else [],
                             port.snapshot()[1]["mail_checks"])


if __name__ == "__main__":
    unittest.main()
