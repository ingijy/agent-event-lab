"""A named text feed and a local meter share one authenticated keyboard."""
import unittest

from eventlab.facts import Feed
from eventlab.hub import EventHub
from eventlab.integrated import IntegratedSession
from eventlab.meters import MeterSpec
from eventlab.topic_change import TopicOptions


class SourceScope(unittest.TestCase):
    def desk(self, lines, *, opt=True, extra=True):
        got, read = [], []
        source = Feed(lambda k: read.append(k), lambda *a: False)
        hub = EventHub("me", {"arts": source, "tools": source})
        specs = {"s": MeterSpec("展架", "剩余册数", "册", 45, 1, 5000)} if extra else None
        ctx = IntegratedSession(hub, specs, source_labels={"arts": "展品公告", "tools": "借阅台"},
                                receiver=lambda n: got.append(n) or True,
                                instant_topics=("arts",) if opt else (), on_chat_limit="report")
        try:
            for seq, line in enumerate(lines, 1):
                ctx.owner.submit(seq, line)
        finally:
            hub.close()
        self.assertEqual(ctx.run(None, max_calls=0)["calls"], 0)
        self.assertFalse(read)
        return ctx.topics, got[-1]

    def test_status_is_scoped_even_if_general_preferences_have_an_answer(self):
        state, note = self.desk(["关注 tools「钻头」", "关注 arts「借展」",
                                 "展品公告的借展提醒现在开着还是关着？"])
        self.assertIn("借展", note.text)
        self.assertNotIn("钻头", note.text)
        self.assertEqual(len(state), 2)
        self.assertNotIsInstance(note, TopicOptions)

    def test_new_literal_must_be_reviewed_before_change(self):
        for extra in (True, False):
            for sentence in ("给我在展品公告加个关键词，叫借展。", "展品公告一提到借展的消息就提醒我。",
                             "我想关注展品公告，关键词是借展。"):
                with self.subTest(extra=extra, text=sentence):
                    state, note = self.desk([sentence], extra=extra)
                    self.assertEqual(state, ())
                    self.assertIsInstance(note, TopicOptions)
                    offer, = note.options
                    self.assertEqual((offer.action, offer.source, offer.term), ("follow", "arts", "借展"))

    def test_drop_is_grounded_to_exact_source_and_existing_topic(self):
        lines = ["关注 tools「借展」", "关注 arts「借展」", "展品公告里借展这个提醒帮我取消。"]
        state, note = self.desk(lines)
        self.assertEqual(len(state), 2)
        offer, = note.options
        self.assertEqual((offer.action, offer.source, offer.term), ("unfollow", "arts", "借展"))

    def test_never_suggest_the_reverse_when_no_change_is_needed(self):
        for lines in (["请帮我把展品公告的“特展”关注撤掉吧。"],
                      ["关注 arts「特展」", "给我在展品公告加个关键词：“特展”。"]):
            with self.subTest(lines=lines):
                state, note = self.desk(lines)
                self.assertNotIsInstance(note, TopicOptions)
                self.assertEqual(len(state), len(lines)-1)

    def test_conflicts_and_partial_subjects_do_not_silently_become_writes(self):
        for line in ("我在想，展品公告里的借展和返还，我只关注其中一项。", "展品公告和借阅台里提到借展，请提醒我。",
                     "展品公告，关键词是借展，只在周末提醒我。", "帮我看看展品公告里借展的提醒是保留还是取消？",
                     "展品公告的借展提醒先别取消。", "展品公告的借展提醒怎么取消？"):
            with self.subTest(line=line):
                state, note = self.desk(["关注 arts「借展」", line])
                self.assertEqual(state, (("arts", "借展"),))
                self.assertNotIsInstance(note, TopicOptions)

    def test_registered_alias_prefix_never_matches_other_code(self):
        state, note = self.desk(["关注 arts「X-1」", "取消展品公告的 X-12 提醒。"])
        self.assertEqual(state, (("arts", "X-1"),))
        self.assertNotIsInstance(note, TopicOptions)
