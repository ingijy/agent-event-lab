"""A selected pending answer can be held without spending another model call."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest

from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.owner import OwnerInput
from eventlab.questions import parse_edit
from eventlab.session import Session


def reply(job):
    text = '{"action":"NEW","text":"另件"}' if hasattr(job, "reference") else "原件"
    return Reply(text, usage=(3, 1), finish_reason="stop")


class PinQuestion(unittest.TestCase):
    def test_queued_one_only_and_explicit_controls(self):
        for text in ("查看暂存提问 1", "解释“暂存提问 1”", "暂存提问 0", "暂存提问 1 再发给别人"):
            self.assertIsNone(parse_edit(text))
        box, notes = LiveInbox(), []
        a, b = OwnerInput(box, "a"), OwnerInput(box, "b")
        a.post(1, "拟一行入库说明。")
        b.post(2, "暂存提问 1")
        a.post(2, "暂存提问 1")
        a.post(3, "暂存提问 1")
        a.post(4, "确认提问 1")
        b.post(3, "保留提问 1")
        b.post(4, "查看暂存提问")
        a.post(5, "查看暂存提问")
        box.close()
        app = Session(box, receiver=lambda n: notes.append(n) is None)
        result = app.run(reply, max_calls=1)
        self.assertEqual((result["held"], result["answers"], result["calls"]), (1, 0, 1))
        found = {n.origin: n for n in notes if n.kind == "notice" and n.origin}
        self.assertEqual(found["a", 2].targets, (1,))
        self.assertEqual(found["a", 2].choices, ("保留提问 1", "/撤 1"))
        self.assertEqual(found["a", 3].label, "未更改")
        self.assertEqual(found["b", 2].label, "未更改")
        self.assertEqual(found["b", 4].targets, ())
        self.assertEqual(found["a", 5].targets, (1,))

    def test_raw_chat_cannot_pin_release_or_discard_held_answer(self):
        for raw in ("暂存提问 1", "保留提问 1", "/撤 1"):
            box, notes = LiveInbox(), []
            owner = OwnerInput(box)
            owner.post(1, "给一条打样提示。")
            if raw != "暂存提问 1":
                owner.post(2, "暂存提问 1")
            box.post("chat", owner.key, 3, raw, ordered=True)
            box.close()
            app = Session(box, receiver=lambda n: notes.append(n) is None)
            result = app.run(reply, max_calls=1)
            self.assertEqual(result["calls"], 1)
            self.assertEqual(result["answers"], int(raw == "暂存提问 1"))
            self.assertEqual(result.get("held", 0), int(raw != "暂存提问 1"))

    def test_cancel_before_start_and_legacy_unheld_cancel(self):
        box, notes = LiveInbox(), []
        owner = OwnerInput(box)
        owner.post(1, "草拟一段简报。")
        owner.post(2, "暂存提问 1")
        owner.cancel(3, 1)
        box.post("chat", "legacy", 1, "旧入口提问")
        box.post("chat", "legacy", 2, "/撤 1")
        box.close()
        result = Session(box, receiver=lambda n: notes.append(n) is None).run(None, max_calls=0)
        self.assertEqual((result["calls"], result["answers"], result["superseded"]), (0, 0, 2))

    def test_before_and_after_final_write_check(self):
        for before in (True, False):
            box, notes = LiveInbox(), []
            owner = OwnerInput(box)

            class Boundary(Session):
                sent = False

                def pending_question_change(self, job):
                    if self.sent:
                        return super().pending_question_change(job)
                    self.sent = True
                    if before:
                        owner.post(2, "暂存提问 1")
                    wait = super().pending_question_change(job)
                    if not before:
                        owner.post(2, "暂存提问 1")
                    box.close()
                    return wait

            owner.post(1, "拟一个书签标题。")
            app = Boundary(box, receiver=lambda n: notes.append(n) is None)
            result = app.run(reply, max_calls=1)
            self.assertEqual((result["answers"], result.get("held", 0)), (int(not before), int(before)))
            self.assertEqual(notes[-1].label, "待确认" if before else "未更改")
            self.assertEqual(app.usage()["total"], 4)

    def test_busy_other_answer_arrives_before_explicit_choice(self):
        for conversation in (False, True):
            for choice in ("保留提问 1", "/撤 1"):
                box, notes = LiveInbox(), []
                owner = OwnerInput(box)
                ready = {1: Event(), 2: Event()}
                release, held, other = Event(), Event(), Event()

                def provider(job):
                    ready[job.events[0].seq].set()
                    self.assertTrue(release.wait(5))
                    return reply(job)

                def write(n):
                    notes.append(n)
                    if n.label == "待确认" and n.targets == (1,):
                        held.set()
                    if n.kind == "answer" and n.answer_to == 2:
                        other.set()
                    return True

                app = Session(box, slots=2, conversation=conversation, receiver=write)
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(app.run, provider, max_calls=2)
                    try:
                        owner.post(1, "写一行盘点说明。")
                        owner.post(2, "另拟一个班会标题。")
                        self.assertTrue(all(flag.wait(3) for flag in ready.values()))
                        owner.post(3, "暂存提问 1")
                        self.assertTrue(held.wait(3))
                        release.set()
                        self.assertTrue(other.wait(3))
                        self.assertEqual([n.answer_to for n in notes if n.kind == "answer"], [2])
                        owner.post(4, choice)
                    finally:
                        release.set()
                        box.close()
                    result = future.result(5)
                self.assertEqual([n.answer_to for n in notes if n.kind == "answer"],
                                 [2, 1] if choice.startswith("保留") else [2])
                self.assertEqual((result["calls"], app.usage()["total"], result.get("held", 0)), (2, 8, 0))


if __name__ == "__main__":
    unittest.main()
