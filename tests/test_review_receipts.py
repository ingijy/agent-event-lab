"""An observer cannot grant review, publication or read evidence by itself."""
import unittest
from pathlib import Path

from eventlab.domain import Event
from eventlab.model import Reply
from eventlab.review_receipts import RecordedReview
from eventlab.runtime import simulate_engine
from eventlab.triage import METHODS, OVERLAP, ReviewEngine, feed


def message(seq, text):
    return Event((seq - 1) * 100, "group", "m", seq, text)


class ReviewReceiptTests(unittest.TestCase):
    def test_unreviewed_is_not_a_negative_and_next_edit_replaces_pending(self):
        engine = RecordedReview("screen", "配送")
        engine.arrive(message(1, "负责跑腿的同学，请来取文件"))
        unexamined, = engine.ledger.pending_semantic()
        self.assertEqual(unexamined.reason, "filtered")
        self.assertIsNone(engine.ledger.view("group/m"))
        engine.arrive(message(2, "@我 这个文件已作废"))
        self.assertEqual(unexamined.disposition, "superseded")
        engine.flush(340)
        engine.finish(engine.take(340), 340, 390, Reply('{"show":[]}'))
        self.assertFalse(engine.ledger.pending_semantic())
        self.assertEqual(engine.ledger.receipts[-1].disposition, "declined")
        self.assertIsNone(engine.ledger.view("group/m")["delivered_at"])

    def test_invalid_is_retained_with_original_reference(self):
        for reply in (Reply("{}"), Reply('{"show":[1]}', finish_reason="length")):
            engine = RecordedReview("each", "配送")
            event = message(1, "送文件")
            engine.arrive(event)
            engine.finish(engine.take(0), 0, 7, reply)
            rec, = engine.ledger.pending_semantic()
            self.assertIs(rec.event, event)
            self.assertEqual(rec.reason, "invalid")
            self.assertFalse(engine.ledger.deliveries)

    def test_queued_old_choice_cannot_decline_or_send_new_card(self):
        engine = RecordedReview("each", "配送")
        engine.arrive(message(1, "去南门"))
        job = engine.take(0)
        engine.arrive(message(2, "去北门"))
        engine.finish(job, 0, 100, Reply('{"show":[1]}'))
        pending, = engine.ledger.pending_semantic()
        self.assertEqual((pending.event.seq, pending.reason), (2, "awaiting_review"))
        self.assertFalse(engine.ledger.deliveries)
        engine.finish(engine.take(100), 100, 101, Reply('{"show":[1]}'))
        self.assertEqual(engine.out["dropped"], 1)
        only, = engine.ledger.deliveries
        self.assertEqual((only.at, only.text), (101, "去北门"))
        self.assertIsNone(engine.ledger.view(only.item)["read_at"])

    def test_filtered_edit_withdraws_a_previously_delivered_version(self):
        engine = RecordedReview("screen", "配送")
        engine.arrive(message(1, "@我 帮忙取文件"))
        engine.flush(240)
        engine.finish(engine.take(240), 240, 260, Reply('{"show":[1]}'))
        engine.arrive(Event(270, "group", "m", 2, "已撤回"))
        self.assertEqual(engine.ledger.pending_semantic()[0].event.seq, 2)
        view = engine.ledger.view("group/m")
        self.assertEqual((view["status"], view["withdrawn_at"]), ("withdrawn", 270))
        self.assertFalse(view["unread_after_delivery"])

    def test_explicit_receipt_and_next_edited_version(self):
        engine = RecordedReview("each", "配送")
        engine.arrive(message(1, "去南门"))
        engine.finish(engine.take(0), 0, 50, Reply('{"show":[1]}'))
        engine.ledger.mark_read(engine.ledger.deliveries[0].revision_id, 60)
        engine.arrive(message(2, "去北门"))
        engine.finish(engine.take(100), 100, 105, Reply('{"show":[1]}'))
        self.assertEqual(engine.ledger.counts(), {"initial": 1, "new_after_read": 1})
        self.assertIsNone(engine.ledger.view("group/m")["read_at"])

    def test_no_change_to_output_or_order(self):
        events = feed(["同学请去搬箱子", "@我 看清单", "配送同学请取件", "完成"] * 6)
        for policy in (*METHODS, *OVERLAP):
            for slots in (1, 2):
                with self.subTest(policy=policy, slots=slots):
                    args = policy, "配送", slots
                    engine = RecordedReview(*args)
                    expected = simulate_engine(events, ReviewEngine(*args))
                    self.assertEqual(simulate_engine(events, engine), expected)
                    self.assertEqual(len(engine.ledger.receipts), 24)
                    self.assertEqual(len(engine.ledger.pending_semantic()), len(expected["excluded"]))
                    self.assertEqual([(d.item, d.at, d.text) for d in engine.ledger.deliveries],
                                     [(n["key"], n["at"], n["text"]) for n in expected["notifications"]])

    def test_transport_abort_remains_incomplete_and_searchable(self):
        engine = RecordedReview("each", "配送")
        engine.arrive(message(1, "送文件"))
        with self.assertRaises(TimeoutError):
            engine.provider_error(engine.take(0), 0, 100, TimeoutError())
        self.assertEqual(engine.ledger.pending_semantic()[0].reason, "provider_error")
        self.assertFalse(engine.ledger.deliveries)

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "evidence" / "public-3b-1.jsonl").is_file(),
        "Archive required: public-3b-1.jsonl",
    )
    def test_archived_public_replies_replay_without_dropping_unreviewed_text(self):
        from experiments.observe_receipts import observe
        counts = observe()
        self.assertEqual(len(counts), 4)
        self.assertTrue(all(sum(v.values()) == 96 for v in counts.values()))
        self.assertEqual(counts["screen"], dict(declined=12, delivered=12, filtered=72))
