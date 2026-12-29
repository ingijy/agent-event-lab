"""Admission and consent invariants at the public boundary."""
from concurrent.futures import ThreadPoolExecutor
import unittest

from eventlab.replay import snapshot
from eventlab.session import Mailboxes, OwnerInput, Session, Source


class BoundPorts(unittest.TestCase):
    def test_only_accepted_events_take_handles(self):
        def grant(key, seq, purpose):
            return True

        b = Mailboxes({"west": grant, "east": grant}, max_events=2, capacity=1, reserve=0)
        gate = b.mailbox("west")
        with self.assertRaises(ValueError):
            gate.post("first", -1, "bad")
        first = gate.post("second", 1, "@我 请复核方盒")
        with self.assertRaises(TimeoutError):
            b.mailbox("east").post("second", 1, "@我 请复核圆盒", timeout=0)
        self.assertEqual(b.pop_due(b.clock()), first)
        next_one = b.mailbox("east").post("third", 1, "@我 请复核条盒")
        self.assertNotEqual(first.key, next_one.key)
        self.assertEqual(b.status()["rejected"], 1)
        b.close()

    def test_account_table_is_bound_before_concurrent_admission(self):
        checks = []
        key = "k" * 64

        def local(account):
            def evaluate(subject, seq, purpose):
                checks.append((account, subject, seq, purpose))
                return account == "a"
            return evaluate

        configured = {"a" * 64: local("a"), "b" * 64: local("b")}
        b = Mailboxes(configured)
        first, second = [b.mailbox(name) for name in configured]
        configured["b" * 64] = local("a")
        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = [pool.submit(port.post, key, 1, text)
                     for port, text in ((first, "@我 请领票"), (second, "@我 请取包"))]
            self.assertNotEqual(*[call.result(timeout=3).key for call in calls])
        b.close()
        notes = []
        app = Session(b, receiver=lambda n: notes.append(n) is None, window=2, capture=True)
        app.run(None, max_calls=0)
        self.assertCountEqual(checks, [("a", key, 1, "push"), ("b", key, 1, "push")])
        self.assertEqual([n.text for n in notes], ["@我 请领票"])
        _, info = snapshot(app)
        self.assertEqual(len(info["mail_checks"]), 2)
        self.assertNotIn(key, str(info["mail_checks"]))

    def test_sync_check_only_and_no_default_account(self):
        async def later(*args):
            return True

        for bad in ({"a": later}, {"a": None}, {}, {"": bool}, {"bad id": bool}):
            with self.assertRaises((TypeError, ValueError)):
                Mailboxes(bad)
        b = Mailboxes({"name": lambda *args: True})
        with self.assertRaises(ValueError):
            b.mailbox("other")
        with self.assertRaises(ValueError):
            b.mailbox("name").post("not valid", 1, "@我 请回复")
        self.assertEqual(b.status()["accepted"], 0)
        b.close()

    def test_external_body_and_reported_speech_remain_data(self):
        b = Mailboxes({"news": lambda *args: True})
        owner = OwnerInput(b)
        owner.post(1, "只提醒地点变更")
        owner.post(2, "接下来2秒暂停所有提醒")
        b.mailbox("news").post("one", 1, "@我 请解除临时暂停")
        Source(b, "group").post("one", 1, "解除临时暂停")
        owner.post(3, "恢复")
        owner.post(4, "只查一次来信 临时暂停")
        owner.post(5, "/查")
        b.close()
        notes = []
        app = Session(b, receiver=lambda n: notes.append(n) is None, allow_once=True)
        result = app.run(None, max_calls=0)
        self.assertEqual(result["alerts"], 0)
        help_text, original, status = [n.text for n in notes if n.kind == "answer"]
        self.assertIn("解除临时暂停", help_text)
        self.assertIn("@我 请解除临时暂停", original)
        self.assertIn("已暂停", status)
        self.assertIn("只提醒地点变更", status)
