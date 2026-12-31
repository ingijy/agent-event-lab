"""Transport failures must not silently become negative decisions or free tokens."""
import unittest

from eventlab.dialogue import DialogueEngine
from eventlab.domain import Event
from eventlab.model import Reply, StreamError
from eventlab.runtime import drive, realtime
from eventlab.scoring import measure, savings


def arrivals():
    return [
        Event(0, "organizer", "gate", 1, "东门"),
        Event(20, "chat", "ask", 1, "在哪个门集合？"),
        Event(22, "inbox", "new", 1, "@我 确认题目"),
    ]


class RecoveryTests(unittest.TestCase):
    def test_partial_meter_does_not_abort_local_reads_or_credit_savings(self):
        attempted = []
        def fail_once(job):
            attempted.append(job.events[0].key)
            if len(attempted) == 1:
                raise StreamError("bad termination", (100, 4))
            return Reply('{"show":[1]}', 3, (35, 4), "stop")

        run = drive(arrivals(), fail_once, DialogueEngine("delta"))
        self.assertEqual(attempted, ["gate", "new"])
        self.assertEqual([r["key"] for r in run["notifications"]], ["new"])
        self.assertEqual(run["chats"][0]["answer"], "集合地点为东门。")
        m = measure(run)
        self.assertEqual((m["requests"], m["provider_errors"], m["known_tokens"]), (2, 1, 143))
        self.assertEqual(m["missing_usage"], 0)
        self.assertIsNone(m["total_tokens"])
        self.assertIsNone(savings(m, m))

    def test_failed_chat_is_not_a_completed_answer(self):
        def reject(job):
            raise TimeoutError("do not leak service diagnostics")
        run = drive([Event(0, "chat", "ask", 1, "帮忙翻译")], reject, DialogueEngine())
        self.assertEqual(run["chats"], [])
        self.assertEqual(run["failures"][0]["kind"], "chat")
        self.assertEqual(measure(run)["failed_chats"], 1)
        self.assertNotIn("do not leak", str(run))
        self.assertEqual(measure(run)["missing_usage"], 1)

    def test_original_replay_still_aborts_and_programming_errors_propagate(self):
        def transport(job):
            raise TimeoutError()
        def bug(job):
            raise ValueError("program error")
        with self.assertRaises(TimeoutError):
            realtime(arrivals(), transport, method="delta")
        with self.assertRaises(ValueError):
            drive(arrivals(), bug, DialogueEngine("delta"))
        with self.assertRaisesRegex(RuntimeError, "budget"):
            drive(arrivals(), transport, DialogueEngine("delta"), max_calls=1)
