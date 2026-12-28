"""Synthetic adapter and two-arm evidence only. No network or model."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay_pair as pair


def sample(slots=1):
    events = [dict(at_ms=7, source="keyboard", kind="chat", payload="status"),
              dict(at_ms=1, source="sensor", kind="signal", payload=0),
              dict(at_ms=7, source="mail", kind="signal", payload="news")]
    digest = pair.replay(events, lambda event: None)
    expected = dict(stream_sha256=digest, protocol="fixture",
                    targets=[[dict(to="A", by_ms=4, critical=True)],
                             [dict(to="B", by_ms=12, critical=False)], []])
    direct = dict(arm="direct", complete=True, seen=[0, 1, 2], stream_sha256=digest,
                  condition=dict(archive="a"*64, model="local", environment="test", slots=slots, protocol="fixture"),
                  calls=[dict(id=str(i), event=i, start_ms=t, end_ms=t+1, input=8, output=2, ok=True)
                         for i,t in enumerate((1, 7, 8))],
                  receipts=[dict(event=0, to="A", at_ms=4, correct=True),
                            dict(event=1, to="B", at_ms=10, correct=True)])
    candidate = deepcopy(direct)
    candidate["arm"] = "candidate"
    candidate["calls"].pop()
    return events, expected, direct, candidate


class Pair(unittest.TestCase):
    def test_ties_and_current_event_only(self):
        events, expected, *_ = sample()
        seen = []
        def adapter(row):
            seen.append(row["source"])
            self.assertEqual(set(row), {"source","at_ms","payload","kind"})
            row.clear()
        self.assertEqual(pair.replay(events, adapter), expected["stream_sha256"])
        self.assertEqual(seen, ["sensor", "keyboard", "mail"])
        self.assertEqual(events[0]["kind"], "chat")
        events[0]["answer"] = "forbidden"
        with self.assertRaises(ValueError):
            pair.replay(events, adapter)

    def test_equal_totals_hide_recipient_error(self):
        rows = sample()
        rows[3]["receipts"][0]["to"] = "B"
        out = pair.compare(*rows)
        self.assertEqual(out["direct"]["received"], out["candidate"]["received"])
        self.assertEqual(out["candidate"]["critical_missed"], 1)
        self.assertEqual(out["new_failures"], [(0,"A","missed"),(0,"B","extra")])
        self.assertEqual(out["candidate"]["chat_latency"]["p95_ms"], 3)
        self.assertEqual(out["saved_tokens"], 10)

    def test_chats_retries_and_duplicates(self):
        rows = sample()
        b = rows[3]
        b["calls"].append(dict(id="retry", event=1, start_ms=8, end_ms=9, input=11, output=2, ok=False))
        b["receipts"][1].update(at_ms=13, correct=False)
        b["receipts"].append(dict(b["receipts"][0]))
        out = pair.compare(*rows)
        self.assertEqual(out["candidate"]["failed_calls"], 1)
        self.assertEqual(out["candidate"]["tokens"], 33)
        self.assertEqual(out["candidate"]["chat_correct_on_time"], 0)
        self.assertEqual(out["saved_tokens"], -3)
        self.assertEqual(out["new_failures"], [(0,"A","extra"),(1,"B","incorrect"),(1,"B","late")])

    def test_late_critical_delivery_and_call_delay(self):
        rows = sample()
        rows[3]["receipts"][0]["at_ms"] = 5
        out = pair.compare(*rows)
        self.assertEqual(out["baseline"], "per_event_model")
        self.assertEqual(out["direct"]["first_call_delay"]["max_ms"], 1)
        self.assertEqual(out["candidate"]["critical_missed"], 0)
        self.assertEqual(out["candidate"]["critical_correct_on_time"], 0)
        self.assertEqual(out["new_failures"], [(0,"A","late")])

    def test_slots_and_zero_denominator(self):
        for slots in (1, 2):
            rows = sample(slots)
            rows[2]["calls"][1]["end_ms"] = 9
            for c in rows[2]["calls"]:
                c.update(input=0, output=0)
            if slots == 1:
                with self.assertRaises(ValueError):
                    pair.compare(*rows)
            else:
                self.assertIsNone(pair.compare(*rows)["saved_fraction"])

    def test_meter_and_incomplete_attempt(self):
        rows = sample()
        self.assertFalse(pair.compare(*rows)["meters_matched"])
        for run in rows[2:]:
            n=len(run["calls"])
            run["meter"]=dict(calls=n,input=n*8,output=n*2)
        self.assertTrue(pair.compare(*rows)["meters_matched"])
        rows[3]["calls"].pop()
        with self.assertRaises(ValueError):
            pair.compare(*rows)

    def test_incomplete_and_noncomparable_pairs(self):
        for mutate in (lambda a: a[1]["targets"].pop(), lambda a: a[2]["calls"].pop(),
                       lambda a: a[3].update(complete=False), lambda a: a[3]["seen"].reverse(),
                       lambda a: a[3]["condition"].update(archive="b"*64),
                       lambda a: a[3]["condition"].update(model="another"),
                       lambda a: a[3]["calls"][0].update(input=None),
                       lambda a: a[3]["calls"][0].update(output=False),
                       lambda a: a[0][0].update(at_ms=6)):
            rows = sample()
            mutate(rows)
            with self.assertRaises(ValueError):
                pair.compare(*rows)
