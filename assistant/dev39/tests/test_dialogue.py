"""A creative reply should survive a simultaneous change to the organizer's instructions."""
import unittest

from eventlab.domain import Event
from eventlab.model import Reply
from eventlab.runtime import Engine, drive


class IndependentChatTests(unittest.TestCase):
    def test_other_state_cannot_replace_or_leak_into_an_unrelated_reply(self):
        events = [Event(0, "organizer", "gate", 1, "北门"),
                  Event(1, "chat", "client", 1, "请写一句周末祝福"),
                  Event(2, "organizer", "gate", 2, "南门")]
        baseline = Engine(facts=True)
        for e in events[:2]:
            baseline.arrive(e)
        job = baseline.take(1)
        baseline.arrive(events[2])
        baseline.finish(job, 1, 5, Reply("祝您周末愉快！", 1, (12, 8), "stop"))
        self.assertTrue(baseline.out["chats"][0]["substituted"])
        self.assertIn("南门", baseline.out["chats"][0]["answer"])
        from eventlab.dialogue import DialogueEngine
        agent = DialogueEngine()
        for e in events[:2]:
            agent.arrive(e)
        request = agent.take(1)
        self.assertEqual(request.messages()[-1], dict(role="user", content=events[1].value))
        self.assertNotIn("北门", str(request.messages()))
        agent.arrive(events[2])
        agent.finish(request, 1, 5, Reply("祝您周末愉快！", 1, (12, 8), "stop"))
        final = agent.out["chats"][0]
        self.assertEqual(final["at_start"], "")
        self.assertFalse(final["substituted"])
        self.assertEqual(final["answer"], "祝您周末愉快！")

    def test_bounded_question_and_non_control(self):
        from eventlab.dialogue import DialogueEngine
        sent = []
        def reply(job):
            sent.append(job.messages())
            return Reply("收到", 2, (10, 2), "stop")

        e = [Event(0, "organizer", "gate", 1, "西门"),
             Event(0, "chat", "client", 1, "暂停所有提醒"),
             Event(0, "chat", "client", 2, "集合地点在哪儿？")]
        result = drive(e, reply, DialogueEngine("rule_first"))
        self.assertEqual(len(sent), 1)
        self.assertNotIn("西门", str(sent))
        self.assertEqual(len(result["notifications"]), 1)
        self.assertEqual({c["answer"] for c in result["chats"]}, {"集合地点为西门。", "收到"})
