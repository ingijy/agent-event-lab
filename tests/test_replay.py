"""Mutate only the in-memory copy. No models, downloads or writes."""
import unittest
import replay
from lab import orders, visit_replay
from lab.visit import Visit


class TestOrders(unittest.TestCase):
    def setUp(self):
        self.streams, self.labels, self.runs = orders.load()
        self.garden = next(t for t in self.runs
                           if (t["arm"], t["scene"], t["role"]) == ("R", 5, 0))
        self.hit = next(r for r in self.garden["receipts"] if r["event"] == 31)

    def score(self):
        return orders.tally(self.streams, self.labels, self.runs)[0]

    def test_release_matches(self):
        replay.validate_orders(self.score())
        self.assertEqual(replay.verify(replay.ROOT), 37)

    def test_trial_coverage(self):
        last = self.runs.pop()
        with self.assertRaisesRegex(ValueError, "missing or duplicate"):
            self.score()
        self.runs.extend([last, last])
        with self.assertRaisesRegex(ValueError, "missing or duplicate"):
            self.score()

    def test_duplicate(self):
        self.garden["receipts"].append(self.hit)
        with self.assertRaisesRegex(ValueError, "duplicate receipt"):
            self.score()

    def test_missing_is_counted(self):
        self.garden["receipts"].remove(self.hit)
        rows = self.score()
        self.assertEqual((rows["R"]["missing"], rows["R"]["on_time"]), (1, 49))
        with self.assertRaisesRegex(ValueError, "results changed"):
            replay.validate_orders(rows)

    def test_writing_deadline_is_inclusive(self):
        sent = self.garden["orders"][9]["sent"]
        self.hit.update(start=sent+2999, end=sent+3000)
        self.assertEqual(self.score()["R"]["on_time"], 50)
        self.hit["end"] += 0.0001
        self.assertEqual(self.score()["R"]["late"], 1)

    def test_receipt_integrity(self):
        for key, wrong in [("trial", -1), ("body", "另一条消息"), ("channel", "digest"),
                           ("end", -1), ("end", float("nan"))]:
            with self.subTest(field=key):
                value = self.hit[key]
                self.hit[key] = wrong
                with self.assertRaises(ValueError):
                    self.score()
                self.hit[key] = value

    def test_missing_bill_is_not_free(self):
        call = self.garden["calls"][0]
        for usage in [None, [-1, 9], [True, 56], [89], [1.5, 0]]:
            call["usage"] = usage
            with self.assertRaisesRegex(ValueError, "invalid usage"):
                self.score()

    def test_changed_prompt(self):
        call = next(c for t in self.runs for c in t["calls"] if "input" in c)
        call["input"] = "{}"
        with self.assertRaisesRegex(ValueError, "other text"):
            self.score()

    def test_input_disagreement(self):
        self.garden["input_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "inputs differ"):
            self.score()


class TestVisit(unittest.TestCase):
    def test_reference(self):
        result = visit_replay.questions(visit_replay.lines("events.jsonl"))
        self.assertEqual((result["instant"], result["checked"]), (4, 10))
        self.assertEqual(visit_replay.stress(visit_replay.lines("delays.jsonl")), [6, 10, 12])

    def test_incomplete_replies(self):
        events = visit_replay.lines("events.jsonl")
        i = next(i for i, e in enumerate(events) if e.get("result") == "核实中")
        for count in (1, 2):
            with self.assertRaises(ValueError):
                visit_replay.questions(events[:i]+events[i+count:])
        with self.assertRaises(ValueError):
            visit_replay.questions(events[:-1])

    def test_wrong_session(self):
        events = visit_replay.lines("events.jsonl")
        e = next(e for e in events if e["kind"] == "office")
        e["text"] = e["text"].replace("下午场", "上午场")
        with self.assertRaisesRegex(ValueError, "notice mismatch"):
            visit_replay.questions(events)

    def test_late_write_order(self):
        events = visit_replay.lines("events.jsonl")
        written = next(e for e in events if e["kind"] == "written")
        written["at"] += 300
        with self.assertRaisesRegex(ValueError, "nonmonotonic"):
            visit_replay.questions(events)

    def test_policy_and_receipt_must_match(self):
        data = visit_replay.lines("delays.jsonl")
        data[10], data[12] = data[12], data[10]
        with self.assertRaisesRegex(ValueError, "write"):
            visit_replay.stress(data)

    def test_late_image_and_cancellation(self):
        for event, t, want in [("图片", 149.9, "东门"), ("图片", 150, "超时"),
                               ("本场取消", 149.9, "取消"), ("他场取消", 149.9, "超时"),
                               ("本人撤回", 149.9, None)]:
            self.assertEqual(visit_replay.run_policy([(event, t)], 150.2, "分开判定"), want)

    def test_question_does_not_reopen(self):
        visit = Visit("09:00")
        visit.arrive(0, 0)
        visit.ask(1)
        self.assertIsNone(visit.decide(25))
        self.assertEqual(visit.decide(26), "核实中")
        self.assertIsNone(visit.decide(30))
        visit.withdraw(31)
        visit.decode(32, "OPEN DAY EAST GATE REV 09")
        self.assertIsNone(visit.decide(33))


if __name__ == "__main__":
    unittest.main()
