"""Deterministic owner-input checks. Works on an installed eventlab SDK too."""
from concurrent.futures import ThreadPoolExecutor
import unittest

from eventlab.hub import EventHub, Feed
from eventlab.model import Reply
from eventlab.topic_change import TopicClarification, TopicOptions, TopicSettings
from eventlab.topics import FocusSession, FocusOwner

ASK = "替我留意印刷组的校样"
QUOTE = "替我留意印刷组的「校样」"
NEW = (("press", "校样"),)
OLD = (("press", "色卡"),)


class Handoff(unittest.TestCase):
    def desk(self, case, react=None):
        box = self.box = EventHub("me", {"press": Feed({}.get, lambda *a: False)})
        box.clock = lambda: 77
        self.notes, self.case = [], case
        self.owner = FocusOwner(box, key="desk")

        def receive(note):
            self.notes.append(note)
            if react:
                react(note)
            return True

        self.app = FocusSession(box, receiver=receive, conversation=True,
                                source_labels={"press": "印刷组"})
        return self.owner

    def finish(self, expected, *, provider=None, calls=0):
        with ThreadPoolExecutor(1) as runner:
            task = runner.submit(self.app.run, provider, max_calls=calls)
            try:
                result = task.result(5)
            finally:
                self.box.close()
        self.assertTrue(all(n.at == 77 for n in self.notes))
        self.assertEqual(result["calls"], calls)
        self.assertIsInstance(self.notes[-1], TopicSettings)
        self.assertEqual((self.notes[-1].active, self.app.topics), (expected, expected))

    def test_suggestion_cannot_authorize_a_producer_already_waiting_to_enter(self):
        from threading import Event
        blocked, release = Event(), Event()
        with ThreadPoolExecutor(1) as producer:
            def react(note):
                if isinstance(note, TopicOptions):
                    release.set()
                    task.result(3)
                    u.settings(18)
                    self.box.close()

            u = self.desk("pre_admission", react)
            ordinary = self.box._admit

            def slow(event, timeout, **kw):
                if event.seq == 14:
                    blocked.set()
                    if not release.wait(3):
                        raise TimeoutError("no receipt")
                return ordinary(event, timeout, **kw)

            self.box._admit = slow
            u.work(3, QUOTE)
            task = producer.submit(u.work, 14, "采用关注 3")
            try:
                self.assertTrue(blocked.wait(3))
                self.finish(())
            finally:
                release.set()
        self.assertEqual(self.notes[-2].label, "关注未变")

    def test_early_select(self):
        u = self.desk("early_select")
        u.work(3, ASK)
        u.select(10, 3, "校样")
        u.settings(11)
        self.box.close()
        self.finish(())
        self.assertIsInstance(self.notes[0], TopicClarification)
        self.assertEqual(self.notes[1].label, "关注未变")
        self.assertFalse(any(isinstance(n, TopicOptions) for n in self.notes))

    def test_early_accept_add_replace_remove(self):
        for case, command, initial in (("accept", "采用关注 3", ()),
                                       ("add", "追加关注 3", OLD),
                                       ("replace", "替换关注 3 1", OLD),
                                       ("remove", "采用关注 3", NEW)):
            with self.subTest(case=case):
                u = self.desk("early_" + case)
                if initial:
                    u.follow(1, *initial[0])
                u.work(3, QUOTE)
                u.work(14, command)
                u.settings(18)
                self.box.close()
                self.finish(initial)
                self.assertIsInstance(self.notes[-3], TopicOptions)
                self.assertEqual(self.notes[-2].label, "关注未变")

    def test_receipt_allows_immediate_action(self):
        for worker in (False, True):
            with self.subTest(worker=worker), ThreadPoolExecutor(1) as pool:
                def act(note):
                    # A fresh authenticated handle on the same ordered port.
                    owner = FocusOwner(self.box, "desk")
                    if isinstance(note, TopicClarification):
                        owner.select(8, 3, "校样")
                    if isinstance(note, TopicOptions):
                        owner.work(20, "采用关注 8")
                        owner.settings(21)
                        self.box.close()

                def react(note):
                    if worker:
                        pool.submit(act, note).result(3)
                    else:
                        act(note)

                u = self.desk("receiver_worker" if worker else "receiver_inline", react)
                FocusOwner(self.box, "other").settings(500)
                u.work(3, ASK)
                self.finish(NEW)
                self.assertEqual([n.revision for n in self.notes if isinstance(n, TopicSettings)], [0,1,1])

    def test_other_port_or_intervening_turn(self):
        for turn in ("other", "cancel", "pause"):
            with self.subTest(turn=turn):
                def react(note):
                    if note.kind == "answer" and note.answer_to == 1:
                        u.work(3, QUOTE)
                    if isinstance(note, TopicOptions):
                        if turn == "other":
                            FocusOwner(self.box, "other").work(30, "采用关注 3")
                        elif turn == "cancel":
                            u.cancel(11, 1)
                        else:
                            u.post(11, "/停")
                        u.work(14, "采用关注 3")
                        u.settings(15)
                        self.box.close()
                u = self.desk("intervene_" + turn, react)
                if turn == "cancel":
                    u.post(1, "拟一句标语")
                    self.finish((), provider=lambda job: Reply("试刊"), calls=1)
                    self.assertTrue(any("提问 1 已作废" in n.text for n in self.notes))
                else:
                    u.work(3, QUOTE)
                    self.finish(())
                self.assertEqual(self.notes[-2].label, "关注未变")

    def test_explicit_command_still_works(self):
        u = self.desk("direct")
        u.work(3, QUOTE)
        u.work(4, "关注 press「校样」")
        u.settings(5)
        self.box.close()
        self.finish(NEW)

    def test_delivered_draft_then_topic_then_edit(self):
        def react(note):
            if note.kind == "answer" and note.answer_to == 1:
                u.work(3, QUOTE)
            if isinstance(note, TopicOptions):
                u.edit_answer(4, 1, "写得更短")
                u.work(5, "采用关注 3")
            if note.kind == "answer" and note.answer_to == 4:
                u.settings(6)
                self.box.close()

        def reply(job):
            text = {1: "领取图册", 4: '{"action":"EDIT","text":"领册"}'}
            return Reply(text[job.events[0].seq], usage=(1,1), finish_reason="stop")

        u = self.desk("followup", react)
        u.post(1, "给领取图册写一条说明")
        self.finish((), provider=reply, calls=2)
        self.assertEqual([(n.answer_to, n.text) for n in self.notes if n.kind == "answer"],
                         [(1, "领取图册"), (4, "领册")])
        self.assertIn("关注未变", [n.label for n in self.notes])


if __name__ == "__main__":
    unittest.main()
