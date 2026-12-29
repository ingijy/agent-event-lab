"""Small deterministic interleavings at the input, preparation and output boundaries."""
import io
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout

from eventlab.dialogue import DialogueEngine
from eventlab.domain import Event, MAX_GAP_MS
from eventlab.ingress import LiveInbox
from eventlab.live import Console
from eventlab.runtime import ReplayInput, dispatch


class InterleaveTests(unittest.TestCase):
    def test_cancel_admitted_while_first_answer_is_written_precedes_second_answer(self):
        box = LiveInbox()
        box.post("organizer", "gate", 1, "北门")
        box.post("chat", "q", 1, "有新消息吗？")
        box.post("chat", "q", 2, "我该去哪个门？")
        answers = []

        def cancel():
            box.post("organizer", "gate", 2, "取消", timeout=0)
            box.close()

        class Receiver(io.StringIO):
            def write(self, text):
                n = super().write(text)
                if " ms  答复  " in text:
                    answers.append(text)
                    if len(answers) == 1:
                        # A slow receiver must not hold the producer lock.
                        producer.submit(cancel).result(timeout=2)
                return n

        with ThreadPoolExecutor(1) as producer, redirect_stdout(Receiver()):
            run = box.run(self.fail, Console(), max_calls=0)
        self.assertEqual(len(answers), 2)
        self.assertIn("没有有效的直接提及", answers[0])
        self.assertIn("地点尚未确认", answers[1])
        self.assertEqual(run["ingress"]["consumed"], 4)
        self.assertFalse(run["notifications"])

    def test_unrelated_refills_do_not_have_to_stop_before_a_read(self):
        box = LiveInbox(capacity=4, reserve=1)
        box.post("chat", "q", 1, "有新消息吗？")
        box.post("inbox", "mail", 1, "例行通报")
        seen = []

        class Refill(DialogueEngine):
            def arrive(self, event):
                super().arrive(event)
                if event.source == "inbox":
                    if event.seq < 16:
                        box.post("inbox", "mail", event.seq + 1, "例行通报", timeout=0)
                    else:
                        box.close()

            def log(self, at, kind, text):
                super().log(at, kind, text)
                if kind == "answer":
                    seen.append(box.status()["consumed"])

        run = box.run(self.fail, Refill(), max_calls=0)
        self.assertEqual(len(seen), 1)
        self.assertLess(seen[0], 17)
        self.assertEqual(run["ingress"]["consumed"], 17)
        self.assertTrue(run["ingress"]["complete"])

    def test_ordinary_mail_can_also_withdraw_an_existing_mention(self):
        for key in ("unrelated", "original"):
            with self.subTest(key=key):
                box = LiveInbox()
                box.post("inbox", "original", 1, "@我 确认地址")
                box.post("chat", "q", 1, "有新消息吗？")
                prepared = []

                class DuringRead(DialogueEngine):
                    def prepare_reads(self, at):
                        answers = super().prepare_reads(at)
                        prepared.append(answers[0])
                        if len(prepared) == 1:
                            box.post("inbox", key, 2, "已撤回", timeout=0)
                            box.close()
                        return answers

                run = box.run(self.fail, DuringRead("rule_first", window=2), max_calls=0)
                self.assertEqual(len(run["chats"]), 1)
                self.assertEqual("确认地址" in run["chats"][0]["answer"], key == "unrelated")
                if key == "unrelated":
                    self.assertEqual(len(prepared), 1)

    def test_no_early_flush_across_an_already_due_cancellation(self):
        events = [Event(0, "organizer", "gate", 1, "北门"),
                  Event(0, "chat", "q", 1, "我该去哪个门？"),
                  *(Event(0, "inbox", "mail", i, "例行通报") for i in range(1, 18)),
                  Event(0, "organizer", "gate", 2, "取消")]
        run = dispatch(ReplayInput(events), self.fail, DialogueEngine("rule_first"), max_calls=0)
        self.assertIn("地点尚未确认", run["chats"][0]["answer"])
        self.assertFalse(run["notifications"])

    def test_replay_cannot_use_a_cancellation_until_it_arrives(self):
        source = ReplayInput([Event(0, "organizer", "gate", 1, "北门"),
                              Event(0, "chat", "q", 1, "我该去哪个门？"),
                              Event(1, "organizer", "gate", 2, "取消"),
                              Event(1, "chat", "q", 2, "我该去哪个门？")])
        current = 0
        source.clock = lambda: current

        class NextTick(DialogueEngine):
            def log(self, at, kind, text):
                nonlocal current
                super().log(at, kind, text)
                if kind == "answer":
                    current = 1

        # A final zero-work pause after the last delivery is allowed.
        source.pause = lambda *_: self.assertFalse(source.live())
        run = dispatch(source, self.fail, NextTick(), max_calls=0)
        self.assertEqual([c["answer"] for c in run["chats"]], ["集合地点为北门。", "地点尚未确认。"])

    def test_sample_expiring_during_first_output_is_old_for_next_read(self):
        box = LiveInbox()
        current = 0
        box.clock = lambda: current
        box.post("probe", "case", 1, "27")
        box.post("chat", "q", 1, "温度是多少？")
        box.post("chat", "q", 2, "温度是多少？")
        box.close()

        class DelayedOutput(DialogueEngine):
            def log(self, at, kind, text):
                nonlocal current
                super().log(at, kind, text)
                if kind == "answer":
                    current = MAX_GAP_MS + 1

        run = box.run(self.fail, DelayedOutput(), max_calls=0)
        self.assertIn("27.0", run["chats"][0]["answer"])
        self.assertIn("过期", run["chats"][1]["answer"])
        self.assertEqual(run["chats"][1]["done"], MAX_GAP_MS + 1)
