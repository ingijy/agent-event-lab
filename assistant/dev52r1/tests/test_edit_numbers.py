"""Public desk ports, synthetic inputs and an in-memory receiver. No model service."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from queue import Queue
from threading import Event
import json
import unittest

from eventlab.facts import Feed
from eventlab.hub import EventHub
from eventlab.model import Reply
from eventlab.session import QuestionNotice
from eventlab.topics import FocusOwner, FocusSession


class Desk:
    def __init__(self, *, enabled=True, block=None):
        self.box = EventHub("reader", {"press": Feed({}.get, lambda *args: False)})
        self.owner = FocusOwner(self.box, "desk")
        self.calls, self.writes, self.inbox = [], [], Queue()
        self.block, self.entered, self.release = block, Event(), Event()
        self.app = FocusSession(self.box, receiver=self.write, work="suggest", track_mail=True,
                                conversation=enabled, on_chat_limit="report", slots=2)

    def write(self, note):
        self.writes.append(asdict(note))
        if note.kind != "chat":
            self.inbox.put(note)
        return True

    def respond(self, job):
        event = job.events[0]
        self.calls.append([event.key, event.seq, getattr(job, "reference", None)])
        if event.seq == self.block:
            self.entered.set()
            if not self.release.wait(5):
                raise TimeoutError("test gate")
        text = f"独立成稿 M{event.seq}"
        if getattr(job, "intent_only", False):
            choices = job.response_schema()["properties"]["action"]["enum"]
            text = json.dumps(dict(action="NEW" if "NEW" in choices else "EDIT", text=text))
        return Reply(text, usage=(8, 4), finish_reason="stop")

    def __enter__(self):
        self.pool = ThreadPoolExecutor(1)
        self.future = self.pool.submit(self.app.run, self.respond, max_calls=8)
        return self

    def __exit__(self, *exc):
        self.release.set()
        self.box.close()
        self.pool.shutdown()
        self.summary = self.future.result()

    def send(self, operation=None, *args):
        if operation:
            operation(*args)
        return self.inbox.get(timeout=4)


class EditNumbers(unittest.TestCase):
    def rejected(self, d, seq, target, expected, owner=None, body="按留样 P71 缩短。"):
        caller = owner or d.owner
        before = len(d.calls)
        note = d.send(caller.edit_line, seq, f"改答 {target} {body}")
        self.assertIsInstance(note, QuestionNotice)
        self.assertEqual((note.label, note.owner_key, note.answer_to, note.targets, note.choices),
                         ("未更改", caller.key, seq, expected, ()))
        self.assertEqual(len(d.calls), before)
        if expected:
            self.assertIn("、".join(map(str, expected)), note.text)
        for private in ("纸样", "M", "P71", "侧窗", "留样"):
            self.assertNotIn(private, note.text)
        return note

    def test_work_lookup_then_two_answers(self):
        with Desk() as d:
            o = d.owner
            d.send(o.work, 1, "查看待办")
            d.send(o.post, 2, "查来信 卡盒")
            for n in (3, 4):
                note = d.send(o.post, n, f"替纸样 J{n} 写封签。")
                self.assertIn(f"〔提问 {n}〕", note.linked_line())
            hint = self.rejected(d, 5, 1, (3, 4))
            change = d.send(o.edit_line, 6, f"改答 {hint.targets[0]} 改成短句 P82。")
            self.assertEqual((change.label, change.targets), ("更正", (3,)))
            self.assertEqual(d.send().answer_to, 6)
            self.rejected(d, 7, 3, (4, 6))
        self.assertEqual([c[1] for c in d.calls], [3, 4, 6])
        self.assertEqual(d.calls[-1][2], 3)
        self.assertEqual(d.app.usage()["total"], 36)

    def test_exclude_pending_and_bound(self):
        for editing in (False, True):
            with self.subTest(editing=editing), Desk(block=4) as d:
                o = d.owner
                d.send(o.post, 2, "纸样乙。")
                if editing:
                    o.edit_line(4, "改答 2 缩短。")
                else:
                    o.post(4, "纸样丙。")
                self.assertTrue(d.entered.wait(4))
                self.rejected(d, 5, 1, () if editing else (2,))

    def test_port_withdraw_clear_and_invalid_action(self):
        with Desk() as d:
            o, other = d.owner, FocusOwner(d.box, "second")
            d.send(o.post, 2, "纸样甲。")
            self.rejected(d, 3, 2, (), owner=other)
            d.send(other.post, 4, "侧窗纸样。")
            self.rejected(d, 5, 2, (4,), owner=other)
            self.rejected(d, 5, 4, (2,))
            self.rejected(d, 6, 1, (), body="/停")
            d.send(o.cancel, 7, 2)
            self.rejected(d, 8, 2, ())
            d.send(o.post, 9, "纸样乙。")
            d.send(o.post, 10, "清空对话")
            self.rejected(d, 11, 9, ())
            self.rejected(d, 6, 2, (4,), owner=other)

    def test_history_and_pause(self):
        with Desk() as d:
            for n in range(1, 6):
                d.send(d.owner.post, n, f"纸样 J{n}。")
            self.rejected(d, 6, 1, (2, 3, 4, 5))
            # An unqualified stop applies only to unwritten replies. Ask
            # about an ambiguous earlier target to pause received drafts.
            held = d.send(d.owner.post, 7, "刚才那个撤回")
            self.assertEqual(held.label, "待确认")
            self.rejected(d, 8, 1, ())
            d.send(d.owner.post, 9, "保留提问 4")
            self.rejected(d, 10, 1, (4,))

    def test_disabled(self):
        with Desk(enabled=False) as d:
            d.send(d.owner.post, 1, "纸样甲。")
            self.rejected(d, 2, 1, ())


if __name__ == "__main__":
    unittest.main()
