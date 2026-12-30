"""Loopback contract tests. These are not results from a language model."""

import json
import threading
import time
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from eventlab.domain import Event
from eventlab.feeds import board, stream
from eventlab.model import LocalModel, Reply, read_stream, selected
from eventlab.runtime import realtime
from eventlab.scoring import measure, savings


@contextmanager
def endpoint(text='{"show":[1]}', include_usage=True, terminate=True, status=200, finish=True):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            requests.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(status)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            if status != 200:
                return
            for part in ["", text[:2], text[2:]]:
                frame = {"choices": [{"delta": {"content": part}}]}
                self.wfile.write(("data: " + json.dumps(frame) + "\n\n").encode())
            if finish:
                self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n')
            if include_usage:
                self.wfile.write(b'data: {"usage":{"prompt_tokens":13,"completion_tokens":5}}\n\n')
            if terminate:
                self.wfile.write(b"data: [DONE]\n\n")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
        worker.start()
        try:
            yield LocalModel("contract-stub", server.server_port, timeout=2), requests
        finally:
            server.shutdown()
            worker.join()


class LiveTests(unittest.TestCase):
    def test_contract_and_accounting(self):
        with endpoint() as (model, requests):
            run = realtime([board()], model)
        self.assertEqual(len(requests), 1)
        path, body = requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertTrue(body["stream_options"]["include_usage"])
        self.assertEqual(body["model"], "contract-stub")
        self.assertNotIn("expected", str(body))
        self.assertEqual(run["notifications"][0]["text"], "集合地点为南门")
        m = measure(run)
        self.assertEqual(m["total_tokens"], 18)
        self.assertEqual(savings(m, m), 0)

    def test_streaming_chat_and_unknown_usage(self):
        with endpoint("您好", include_usage=False) as (model, _):
            r = realtime([Event(0, "chat", "a", 1, "你好")], model)
        self.assertEqual(r["chats"][0]["answer"], "您好")
        self.assertIsNotNone(r["chats"][0]["first"])
        self.assertIsNone(measure(r)["total_tokens"])

    def test_invalid_json_cannot_send_free_text(self):
        with endpoint("go to a different entrance") as (model, _):
            run = realtime([board()], model)
        self.assertEqual(run["notifications"], [])
        self.assertEqual(run["invalid"], 1)
        self.assertIsNone(savings(measure(run), measure(run)))

    def test_provider_can_reject(self):
        with endpoint('{"show":[]}') as (model, _):
            run = realtime([board()], model)
        self.assertFalse(run["notifications"])
        self.assertEqual(run["invalid"], 0)

    def test_bad_indices(self):
        for s in ('{"show":[true]}', '{"show":[0]}', '{"show":[2]}', '{"show":[1,1]}', '[]'):
            with self.assertRaises(ValueError):
                selected(s, ("x",))

    def test_incomplete_stream_or_server_failure(self):
        for opts in [{"terminate": False}, {"status": 503}]:
            with endpoint(**opts) as (model, _):
                with self.assertRaises(RuntimeError):
                    realtime([board()], model)

    def test_missing_stop_preserves_billing_without_delivery(self):
        with endpoint(finish=False) as (model, _):
            with self.assertRaisesRegex(RuntimeError, "finish reason") as err:
                realtime([board()], model)
        self.assertEqual(err.exception.usage, (13, 5))

    def test_stream_timeout(self):
        with self.assertRaisesRegex(RuntimeError, "limit"):
            read_stream([b"data: [DONE]"], time.monotonic() - 3, 1)

    def test_muting_during_blocked_call(self):
        def slow(job):
            time.sleep(.06)
            return Reply('{"show":[1]}')

        events = [board(), Event(12, "control", "prefs", 1, "暂停所有提醒")]
        r = realtime(events, slow)
        self.assertEqual(r["notifications"], [])
        self.assertEqual(r["dropped"], 1)

    def test_throttling_at_two_slots(self):
        lock = threading.Lock()
        active = peak = 0

        def track(job):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(active, peak)
            time.sleep(.02)
            with lock:
                active -= 1
            return Reply('{"show":[1]}')

        events = [Event(0, "inbox", str(i), 1, "@我 测试") for i in range(12)]
        r = realtime(events, track, slots=2)
        self.assertEqual((peak, len(r["notifications"])), (2, 12))

    def test_budget(self):
        with self.assertRaisesRegex(RuntimeError, "budget"):
            realtime(stream("dense"), lambda job: Reply('{"show":[]}'), max_calls=1)


if __name__ == "__main__":
    unittest.main()
