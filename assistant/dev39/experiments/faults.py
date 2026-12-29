"""Real loopback I/O with deliberately synthetic responses. No model or actual token use."""
import argparse
import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from eventlab.dialogue import DialogueEngine
from eventlab.domain import Event
from eventlab.model import LocalModel
from eventlab.runtime import Engine, drive
from eventlab.scoring import measure, savings
from .analyze_roles import check
from .record import Meter, write_line

FAULTS = ("503", "disconnect", "no_done", "broken_json", "timeout")


@contextmanager
def service(fault):
    requests = []
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append("event" if "response_format" in body else "chat")
            fail = len(requests) == 1
            if fail and fault == "disconnect":
                self.close_connection = True
                return
            if fail and fault == "timeout":
                release.wait(3)
                return
            if fail and fault == "503":
                self.send_response(503)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            text = '{"show":[1]}' if "response_format" in body else "OK"
            result = dict(choices=[dict(delta=dict(content=text), finish_reason="stop")])
            self.wfile.write(("data: " + json.dumps(result) + "\n\n").encode())
            self.wfile.write(b'data: {"usage":{"prompt_tokens":13,"completion_tokens":5}}\n\n')
            if fail and fault == "broken_json":
                self.wfile.write(b'data: {"choices":\n\n')
            if not (fail and fault == "no_done"):
                self.wfile.write(b"data: [DONE]\n\n")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
        worker.start()
        try:
            yield LocalModel("fault-fixture", server.server_port, timeout=.3, structured=True), requests
        finally:
            release.set()
            server.shutdown()
            worker.join()


def test_case(fault, recover):
    engine = DialogueEngine("delta") if recover else Engine("delta", facts=True)
    events = [Event(0, "organizer", "gate", 1, "北门"),
              Event(50, "chat", "q", 1, "集合地点在哪？"),
              Event(70, "inbox", "letter", 1, "@我 核对照片"),
              Event(95, "chat", "work", 1, "请只回复 OK")]
    aborted = False
    with service(fault) as (provider, requests):
        meter = Meter(provider)
        try:
            run = drive(events, meter, engine, max_calls=3)
        except Exception:
            if recover or len(meter.calls) != 1 or not meter.calls[0].get("error"):
                raise
            aborted = True
            run = dict(engine.out, mode="aborted")
    check(aborted != recover, "unexpected disposition")
    check(len(requests) == len(meter.calls) == (3 if recover else 1), "lost or retried request")
    check(requests[0] == "event" and meter.peak == 1, "missing initial failure")
    if recover:
        score = measure(run)
        check(score["total_tokens"] is None and savings(score, score) is None, "credited a failure")
        check(score["provider_errors"] == 1 and score["known_tokens"] ==
              (54 if fault in ("no_done", "broken_json") else 36), "incorrect partial receipt")
        check([n["key"] for n in run["notifications"]] == ["letter"], "lost recovery or published error")
        check({q["answer"] for q in run["chats"]} == {"集合地点为北门。", "OK"}, "lost a user turn")
    return dict(source="scripted_loopback", fault=fault, recover=recover, stopped=aborted, requests=requests,
                chats=run["chats"], failures=run.get("failures", []), alerts=run["notifications"],
                receipts=run["calls"], **meter.evidence())


def main(out):
    with out.open("x", encoding="utf-8", newline="\n") as stream:
        for fault in FAULTS:
            for opt in (False, True):
                result = test_case(fault, opt)
                write_line(stream, **result)
                print(fault, "partial" if opt else "abort", result["attempts"][0]["error"],
                      "received", result["requests"], "chats", len(result["chats"]),
                      "alerts", len(result["alerts"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    main(parser.parse_args().out)
