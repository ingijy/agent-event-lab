"""A failed ordinary answer remains a failed, billed attempt. No retries."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest

from eventlab.ingress import LiveInbox
from eventlab.model import ClientStop, IncompleteStream, Reply, StreamError, read_stream
from eventlab.owner import OwnerInput
from eventlab.scoring import measure
from eventlab.session import Session


def refused(job):
    raise StreamError("private detail", status=403)


class ProviderRecovery(unittest.TestCase):
    def test_next_question_after_failure_and_no_false_resume(self):
        for conversation in (False, True):
            box, notes, failed = LiveInbox(), [], Event()
            owner = OwnerInput(box, "desk")

            def receive(note):
                notes.append(note)
                if note.kind == "failure":
                    failed.set()
                return True

            def answer(job):
                if job.events[0].seq == 1:
                    return refused(job)
                return Reply("风物志", usage=(9, 2), finish_reason="stop")

            owner.post(1, "给展板拟个标题。")
            owner.post(2, "暂存提问 1")
            app = Session(box, receiver=receive, conversation=conversation, on_chat_limit="report")
            with ThreadPoolExecutor(max_workers=1) as pool:
                live = pool.submit(app.run, answer, max_calls=2)
                try:
                    self.assertTrue(failed.wait(3))
                    owner.post(3, "查看暂存提问")
                    owner.post(4, "保留提问 1")
                    owner.post(5, "给展台拟个标题。")
                finally:
                    box.close()
                report = live.result(5)
            self.assertEqual([(n.kind, n.origin) for n in notes if n.kind in ("failure", "answer")],
                             [("failure", ("desk", 1)), ("answer", ("desk", 5))])
            self.assertIn("提问 1", next(n.text for n in notes if n.kind == "failure"))
            self.assertEqual(next(n.text for n in notes if n.kind == "answer"), "风物志")
            self.assertFalse(any(n.label == "保留提问" for n in notes))
            self.assertEqual(next(n.targets for n in notes if n.label == "暂存提问"), ())
            self.assertNotIn("private detail", str(notes) + str(app.out))
            self.assertEqual((report["unanswered"], report["answers"], report["calls"]), (1, 1, 2))
            self.assertEqual(app.out["failures"][0]["status"], 403)
            bill = app.usage()
            self.assertEqual((bill["known_input"], bill["known_output"], bill["unknown"], bill["total"]),
                             (9, 2, 1, None))

    def test_known_attempts_do_not_earn_savings_or_release_another_hold(self):
        box, notes = LiveInbox(), []
        owner = OwnerInput(box)
        for seq, text in enumerate(("做一份值班卡。", "拟一条引导语。", "撤回"), 1):
            owner.post(seq, text)
        box.close()

        def answer(job):
            if job.events[0].seq == 1:
                raise IncompleteStream("no reason", (7, 4))
            return Reply("引导语", usage=(4, 1), finish_reason="stop")

        app = Session(box, receiver=lambda n: notes.append(n) is None, on_chat_limit="report")
        report = app.run(answer, max_calls=2)
        self.assertEqual((report["answers"], report["unanswered"], report["held"]), (0, 1, 1))
        self.assertFalse(app._ordinary.paused(owner.key, 1))
        self.assertTrue(app._ordinary.paused(owner.key, 2))
        m = measure(dict(app.out, mode="realtime"))
        self.assertEqual((m["failed_chats"], m["known_tokens"], m["total_tokens"]), (1, 16, None))
        self.assertEqual(app.usage()["total"], 16)

    def test_late_failure_or_cancel_is_charged_once_without_another_receipt(self):
        for error, reason in ((StreamError("late", (6, 1)), "provider_error"), (ClientStop(1, 8), "cancelled")):
            box, notes, started = LiveInbox(), [], Event()
            owner = OwnerInput(box)

            def provider(job):
                started.set()
                self.assertTrue(job.wait_cancelled(3))
                raise error

            owner.post(1, "拟一条回收说明。")
            app = Session(box, receiver=lambda n: notes.append(n) is None, on_chat_limit="report")
            with ThreadPoolExecutor(max_workers=1) as pool:
                live = pool.submit(app.run, provider, max_calls=1)
                try:
                    self.assertTrue(started.wait(3))
                    owner.cancel(2, 1)
                finally:
                    box.close()
                result = live.result(5)
            self.assertEqual((result["superseded"], result["calls"], result["unanswered"]), (1, 1, 0))
            self.assertFalse(any(n.kind in ("answer", "failure") for n in notes))
            self.assertEqual(app.out["calls"][0]["finish_reason"], reason)
            self.assertEqual(app.usage()["total"], None if reason == "cancelled" else 7)

    def test_strict_program_and_receiver_errors_still_surface(self):
        def bug(job):
            raise ValueError("provider code")

        def callback(job):
            def observe(part):
                raise TypeError("host code")
            return read_stream([b'data: {"choices":[{"delta":{"content":"x"}}]}'], 0, 1,
                               clock=lambda: 0, on_content=observe)

        for mode, fn, reject, error in (("raise", refused, False, RuntimeError),
                                        ("report", bug, False, ValueError),
                                        ("report", lambda job: object(), False, RuntimeError),
                                        ("report", callback, False, RuntimeError),
                                        ("report", refused, True, OSError)):
            with self.subTest(mode=mode, provider=fn.__name__, reject=reject):
                box = LiveInbox()
                OwnerInput(box).post(1, "写一句欢迎词。")
                box.close()
                app = Session(box, receiver=lambda n: not (reject and n.kind == "failure"), on_chat_limit=mode)
                with self.assertRaises(error):
                    app.run(fn, max_calls=1)
                self.assertEqual(app.usage()["calls"], 1)
                if reject:
                    self.assertNotIn("failure", app.summary()["by_kind"])


if __name__ == "__main__":
    unittest.main()
