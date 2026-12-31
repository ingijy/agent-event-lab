"""用已安装的 Python 3.10+ 运行 python -I -B -X utf8 check_topic_queue.py。
只用合成回包。事件控制先后，超时只防死锁，不评价速度。
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest

from eventlab.hub import EventHub, Feed
from eventlab.model import Reply
from eventlab.topic_intent import TopicIntent
from eventlab.topic_change import TopicClarification, TopicSettings, TopicOptions
from eventlab.topics import FocusSession, FocusOwner


class TopicQueue(unittest.TestCase):
    def check_queue(self, budget, seats=1, recover=False):
        hub = EventHub("owner", {"desk": Feed({}.get, lambda *args: False)})
        user = FocusOwner(hub)
        entered, release, received = Event(), Event(), Event()
        offered, committed_ack = Event(), Event()
        order, answers, offers, settings, denied = [], [], [], [], []

        receipts = []
        def receive(note):
            receipts.append(note)
            if note.kind == "answer":
                answers.append((note.answer_to, note.text))
            elif note.label == "关注待确认":
                offers.append((note.answer_to, note.choices))
                if note.answer_to == 4:
                    offered.set()
            elif note.label == "关注设置":
                settings.append(note.text)
                if isinstance(note, TopicSettings) and note.revision == 1:
                    committed_ack.set()
            elif isinstance(note, TopicClarification) and "额度已用完" in note.text:
                denied.append(note.answer_to)
            if len(answers) == 2 and (offers or denied):
                received.set()
            return True

        def provider(job):
            seq = job.events[0].seq
            order.append(seq)
            if seq in (1, 2):
                return Reply({1:"247", 2:"72"}[seq], usage=(3,2), finish_reason="stop")
            self.assertIsInstance(job, TopicIntent)
            if budget == 4 and seq == 3:
                entered.set()
                self.assertTrue(release.wait(10), "未收到第 4 句")
            return Reply('{"intent":"follow_topic","term":"排版"}', usage=(8,4), finish_reason="stop")

        app = FocusSession(hub, slots=seats, work="suggest", on_chat_limit="report",
                           source_labels={"desk":"编辑部"}, receiver=receive)
        user.post(1, "13 箱每箱 19 份，共几份？只写数字。")
        user.post(2, "8 箱每箱 9 份，共几份？只写数字。")
        user.work(3, "以后编辑部来信提到排版就提醒我")
        with ThreadPoolExecutor(1) as runner:
            task = runner.submit(app.run, provider, max_calls=budget)
            try:
                if budget == 4:
                    self.assertTrue(entered.wait(10), "第 3 句未进入回答器")
                    user.work(4, "帮我留意编辑部发来的排版消息")
                    release.set()
                self.assertTrue(received.wait(10), (order, answers, offers, denied))
                if recover:
                    self.assertFalse(offers or settings)
                    user.select(4, 3, "排版")
                    # Wait for the actual option, not just admission of the selection.
                    self.assertTrue(offered.wait(10), "未收到第 4 句的关注建议")
                    self.assertEqual(offers, [(4, ("采用关注 4",))])
                    self.assertFalse(settings, "未确认前已变更")
                    user.work(5, offers[0][1][0])
                    self.assertTrue(committed_ack.wait(10), "未收到生效回执")
                    user.settings(6)
                else:
                    user.settings(5)  # 不选择建议，向同一接收器查实际生效的设置
            finally:
                release.set()
                hub.close()
            result = task.result()

        expected = {2:[1,2], 3:[3,1,2], 4:[3,1,4,2]}[budget]
        self.assertEqual(order if seats == 1 else sorted(order), expected)
        self.assertEqual(sorted(answers), [(1,"247"), (2,"72")])
        request = 4 if recover else budget
        expected_offer = [(request, (f"采用关注 {request}",))]
        for note in receipts:
            if note.label != "关注待确认":
                continue
            self.assertIsInstance(note, TopicOptions)
            self.assertEqual(note.revision, 0)
            option, = note.options
            self.assertEqual((option.source, option.term, option.action), ("desk", "排版", "follow"))
            self.assertEqual(note.choices, (option.command,))
            self.assertIn(option.command, note.text)
            self.assertIn(option.description, note.text)
            self.assertIn("排版", option.description)
            self.assertIn("未改设置", note.text)
        self.assertEqual(offers, [] if budget == 2 and not recover else expected_offer)
        self.assertEqual(denied, [3] if budget == 2 else [])
        if budget == 2:
            denial, = [note for note in receipts if isinstance(note, TopicClarification)]
            self.assertEqual((denial.source, denial.terms, denial.revision), ("desk", (), 0))
            self.assertIn("选词 3「原词」", denial.text)
            self.assertIn("未改设置", denial.text)
        if recover:
            saved = [note for note in receipts if isinstance(note, TopicSettings)]
            self.assertEqual(len(saved), 2, [(note.label, note.text) for note in receipts])
            committed, current = saved
            for note in (committed, current):
                self.assertEqual((note.revision, note.active), (1, (("desk", "排版"),)))
            self.assertIn('desk "排版"', current.text)
        else:
            self.assertEqual(settings, ["本次没有关注。"])
        self.assertEqual((result["answers"], result["unanswered"]), (2, int(budget == 2)))
        self.assertEqual((app.usage()["calls"], app.usage()["total"]), (budget, 10 + 12*(budget-2)))

    def test_select_after_limit(self):
        # 确认原词和查回设置都必须仍能使用，不得再占模型额度。
        for seats in (1, 2):
            with self.subTest(seats=seats):
                self.check_queue(2, seats, recover=True)

    def test_queue(self):
        for budget, seats in ((2,1), (2,2), (3,1), (4,1)):
            with self.subTest(budget=budget, seats=seats):
                self.check_queue(budget, seats)


if __name__ == "__main__":
    unittest.main()
