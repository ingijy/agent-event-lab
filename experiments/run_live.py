"""Capture finite multithreaded input from synthetic sources, then replay its exact arrival order."""
import argparse
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import time

from eventlab.cli import fingerprint
from eventlab.dialogue import DialogueEngine
from eventlab.feeds import BOARD_SHA, board, parse_board
from eventlab.live import fixture, play
from eventlab.model import LocalModel
from eventlab.preview import PreviewEngine
from eventlab.runtime import drive
from .host import current_model, session
from .ocr_time import SCRIPT
from .record import Meter, write_line
from .run_joint import ClockTrace, outputs
from .run_roles import sample, warm

BUDGET = 120
ORDERS = {8: "AABBA", 5000: "BBAAB"}  # capture first, followed by four matched replays


class Trace(ClockTrace):
    def __init__(self, inner):
        super().__init__(inner)
        self.arrivals = []

    def arrive(self, event):
        self.arrivals.append(event)
        self.inner.arrive(event)

    def flush(self, at):
        self.timeline.append(["flush", at, len(self.arrivals)])
        self.inner.flush(at)

    def commit_reads(self, answers, started, at):
        self.timeline.append(["read", started, at])
        self.inner.commit_reads(answers, started, at)

    def commit_checked_read(self, answers, started, at, admitted):
        consumed = len(self.arrivals)
        self.timeline.append(["read_one", started, at, consumed, consumed + admitted])
        self.inner.commit_reads(answers, started, at)


def create(arm):
    if arm not in ("A", "B"):
        raise ValueError("unknown arm")
    return (DialogueEngine if arm == "A" else PreviewEngine)()


def public_inputs(burst):
    return [board(), *(e for lane in fixture(burst).values() for e in lane)]


def encode(events, burst):
    records = public_inputs(burst)
    positions = {e.identity: i for i, e in enumerate(records)}
    stamps = [[positions[e.identity], e.at] for e in events]
    if decode(stamps, burst) != events:
        raise ValueError("different public source")
    return stamps


def decode(stamps, burst):
    records = public_inputs(burst)
    if (any(type(i) is not int or type(t) is not int for i, t in stamps)
            or sorted(i for i, _ in stamps) != list(range(len(records)))):
        raise ValueError("duplicate or missing input")
    events = [replace(records[i], at=t) for i, t in stamps]
    if any(a.at > b.at for a, b in zip(events, events[1:])):
        raise ValueError("non-monotone inbox")
    return events


def read_image(info):
    start = time.perf_counter()
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(SCRIPT),
                             "-Count", "1"], capture_output=True, timeout=20)
    info.update(wall_ms=round((time.perf_counter() - start)*1000, 3), returncode=result.returncode)
    result.check_returncode()
    record = json.loads(result.stdout.decode("utf-8-sig"))
    if record["sha256"] != BOARD_SHA:
        raise ValueError("fixture changed")
    info.update(record)
    return parse_board(record["text"], spaced=True)


def trial(burst, arm, model, events, allowance, *, image=read_image):
    engine = Trace(create(arm))
    evidence = {}
    captured = events is None
    meter = Meter(model)
    info = dict(kind="trial", burst=burst, arm=arm, capture=captured)
    try:
        if captured:
            run = play(fixture(burst), lambda: image(evidence), meter, engine, max_calls=allowance)
            info.update(ingress=run["ingress"], image=evidence, stamps=encode(engine.arrivals, burst))
        else:
            drive(events, meter, engine, max_calls=allowance)
        info.update(stream_sha256=fingerprint(engine.arrivals), error=None)
    except Exception as exc:
        info.update(error=type(exc).__name__, image=evidence, processed=len(engine.arrivals))
    info.update(run=outputs(engine), timeline=engine.timeline, **meter.evidence())
    return info, engine.arrivals


def run(path):
    if path.exists():
        raise FileExistsError(path)
    name = "llama3.1:8b"
    with session(name) as (port, host, proc, warnings):
        provider = LocalModel(name, port, timeout=60, structured=True)
        with path.open("x", encoding="utf-8", newline="\n") as f:
            write_line(f, kind="host", host=host, started=datetime.now(timezone.utc).isoformat(),
                       temperature=0, schema=True, max_tokens=256, clock=time.get_clock_info("perf_counter").implementation)
            try:
                warm(provider, f, "index")
                calls = 1
                for n, order in ORDERS.items():
                    events = None
                    for i, arm in enumerate(order):
                        item, received = trial(n, arm, provider, events, min(10, BUDGET - calls))
                        calls += len(item["attempts"])
                        if events is None:
                            events = received
                        write_line(f, **item)
                        if (item["error"] or received != events or warnings or item["run"]["invalid"]
                                or (not i and not item["ingress"]["complete"]) or calls > BUDGET
                                or any(not a.get("usage") or a["finish_reason"] != "stop"
                                       or a["usage"][0] >= host["context"] for a in item["attempts"])):
                            raise RuntimeError("failed, mismatched or incomplete live trial")
                        write_line(f, kind="checkpoint", sample=sample(proc, "cuda"),
                                   resident=current_model(port, host["sha256"]), runner_parallel=host["runner_parallel"])
                        print("burst", n, "trial", i, arm, "calls", calls, flush=True)
                write_line(f, kind="complete", calls=calls, warnings=warnings, runner_parallel=host["runner_parallel"])
            except Exception as exc:
                write_line(f, kind="abort", error=type(exc).__name__, warnings=warnings)
                raise


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    run(p.parse_args().out)
