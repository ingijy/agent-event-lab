"""Consumer checks; exercise the visible answer and digest, not just internal versions."""
import unittest

from eventlab.domain import Event
from eventlab.feeds import stream
from eventlab.model import Reply, fake
from eventlab.runtime import Engine, simulate
from experiments.delivery import revision


def post(at, version, text, key="item"):
    return Event(at, "group", key, version, text)


def ask(at, text="有新消息吗？"):
    return Event(at, "chat", "user", 1, text)


class DeliveryTests(unittest.TestCase):
    def test_public_flood_answer_mentions_the_request(self):
        run = simulate(stream("flood"), method="hybrid")
        self.assertIn("@我 样机演示提前，请到场", run["chats"][0]["answer"])
        self.assertNotIn("温度", run["chats"][0]["answer"])

    def test_message_question_cannot_repeat_an_edit_or_a_revoked_mention(self):
        for updated in ("@我 请明晚送合同", "不必送了"):
            rows = [post(0, 1, "@我 请今晚送合同"), ask(12, "有什么新消息？"),
                    post(40, 2, updated)]
            r = simulate(rows, slots=2)
            answer, = r["chats"]
            self.assertIn("今晚", answer["at_start"])
            self.assertNotIn("今晚", answer["answer"])
            self.assertEqual("明晚" in answer["answer"], updated.startswith("@我 "))
            self.assertTrue(answer["substituted"])

    def test_message_query_is_scoped_and_bounded(self):
        rows = [post(i, 1, f"@我 对照事项{i}", str(i)) for i in range(10)]
        rows += [post(20, 1, "周末聚餐"), ask(21, "谁提到了我？")]
        r = simulate(rows, method="hybrid")
        answer, = r["chats"]
        self.assertIn("对照事项9", answer["answer"])
        self.assertNotIn("对照事项0", answer["answer"])
        self.assertNotIn("周末聚餐", answer["answer"])
        self.assertIn("10", answer["answer"])
        self.assertNotIn("对照事项", simulate(rows[:-1] + [ask(21, "去哪个门？")])["chats"][0]["answer"])

    def test_digest_revision_crossings_and_after_delivery_controls(self):
        for at in (1900, 2100, 2350, 2351):
            for ordinary in (False, True):
                with self.subTest(at=at, ordinary=ordinary):
                    result = revision(at, ordinary=ordinary)
                    self.assertFalse(result["stale"])
                    self.assertTrue(result["corrected"])
                    self.assertEqual(result["old_before_edit"], at > 2350)

    def test_edited_sample_keeps_unrelated_evidence_without_extra_call(self):
        for at in (1900, 2100, 2350):
            with self.subTest(at=at):
                result = revision(at, keep_other=True)
                self.assertTrue(result["other_visible"])
                self.assertFalse(result["stale"])
                self.assertEqual(result["calls"], 2)

    def test_queued_digest_never_sends_edited_text_to_model(self):
        engine = Engine("hybrid")
        engine.arrive(post(0, 1, "别的消息", "other"))
        engine.arrive(post(1, 1, "地点在南门"))
        engine.flush(2000)
        engine.arrive(post(2010, 2, "@我 更正为北门"))
        engine.flush(2100)
        job = engine.take(2100)
        self.assertEqual(job.kind, "event")
        digest = engine.take(2500)
        self.assertEqual(digest.kind, "digest")
        self.assertNotIn("南门", str(digest.messages()))
        self.assertIn("别的消息", str(digest.messages()))
        self.assertEqual(digest.count, 1)

    def test_whole_inflight_summary_is_invalid_if_any_sample_was_edited(self):
        engine = Engine()
        engine.arrive(post(0, 1, "初稿"))
        engine.arrive(post(1, 1, "其余事项", "other"))
        engine.flush(2000)
        job = engine.take(2000)
        engine.arrive(post(2020, 2, "定稿"))
        engine.finish(job, 2000, 2200, Reply("基于初稿捏合的整段旧结论", 7, (12, 11)))
        text = str(engine.out["digests"])
        self.assertNotIn("旧结论", text)
        self.assertIn("其余事项", text)
        self.assertEqual(engine.out["calls"][0]["usage"], (12, 11))

    def test_digest_mute_never_exposes_fallback_and_retries_do_not_invalidate(self):
        for revoke in (True, False):
            engine = Engine()
            engine.arrive(post(0, 1, "仍然有效"))
            engine.flush(2000)
            job = engine.take(2000)
            if revoke:
                engine.arrive(Event(2010, "control", "p", 1, "暂停所有提醒"))
                engine.arrive(Event(2020, "control", "p", 2, "恢复全部提醒"))
            else:
                engine.arrive(post(2010, 1, "仍然有效"))
            engine.finish(job, 2000, 2200, fake(job, 200))
            self.assertEqual(len(engine.out["digests"]), int(not revoke))

    def test_no_extra_model_call_when_all_samples_superseded(self):
        r = simulate([post(0, 1, "初稿"), post(200, 2, "@我 已定稿")])
        self.assertEqual([c["kind"] for c in r["calls"]], ["event"])
        self.assertFalse(r["digests"])
