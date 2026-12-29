"""One public fixed eight-card batch, one ordinary question, one local slot."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import time

from eventlab.cli import fingerprint
from eventlab.model import LocalModel
from eventlab.runtime import drive
from .host import session
from .record import Meter, write_line
from .run_guard import point
from .run_joint import outputs
from .run_live import Trace
from .run_mixed import prepare, SOURCE
from .run_roles import warm
from .yielding import Controlled, INTERRUPTED, Yielding, inputs, schedule

ROOT = Path(__file__).resolve().parents[1]
NAME = "llama3.1:8b"
LIMIT = 141


def capture(model, sample, case, remaining):
    events = inputs(case, sample)
    engine = Yielding(case["arm"], sample["profiles"][case["role"]])
    trace = Trace(engine)
    client = Controlled(engine, model)
    meter = Meter(client)
    error = None
    try:
        drive(events, meter, trace, max_calls=min(3, remaining))
        if trace.arrivals != events or engine.unstarted:
            raise RuntimeError("incomplete source")
    except Exception as exc:
        error = type(exc).__name__
    return dict(stream_sha256=fingerprint(events), error=error, **case, run=outputs(trace),
                timeline=trace.timeline, discarded_bytes=client.discarded, **meter.evidence())


def run(path):
    if path.exists():
        raise FileExistsError(path)
    example, = prepare("example", ROOT)["example"]
    with session(NAME) as (port, host, proc, warnings):
        model = LocalModel(NAME, port, timeout=45, structured=True)
        with path.open("x", encoding="utf-8", newline="\n") as f:
            start = time.perf_counter()
            write_line(f, kind="host", host=host, source=SOURCE["example"][1], temperature=0,
                       schema=True, max_tokens=256, started=datetime.now(timezone.utc).isoformat())
            try:
                warm(model, f, "index")
                calls = 1
                for index, case in enumerate(schedule()):
                    if index % 4 == 0:
                        health = point(port, host, proc, warnings)
                        write_line(f, kind="sample", index=index, **health)
                        if not health["valid"]:
                            raise RuntimeError("resource stop")
                        print("trials", index, "calls", calls, flush=True)
                    t = capture(model, example, case, LIMIT - calls)
                    write_line(f, kind="trial", **t)
                    calls += len(t["attempts"])
                    dropped = t["run"]["interruptions"]
                    complete = [x for x in t["attempts"] if x.get("finish_reason") != INTERRUPTED]
                    if (warnings or t["error"] or t["run"]["invalid"] or dropped != bool(t["discarded_bytes"])
                            or len(t["attempts"]) != 2 + dropped or len(complete) != 2 or calls > LIMIT
                            or any(a.get("finish_reason") != "stop" or not a["usage"]
                                   or not 0 < a["usage"][0] < host["context"] for a in complete)):
                        raise RuntimeError("missing or invalid attempt")
                write_line(f, kind="complete", runner_parallel=host["runner_parallel"], warnings=warnings,
                           elapsed=round(time.perf_counter()-start, 3), calls=calls)
            except Exception as exc:
                write_line(f, kind="abort", error=type(exc).__name__, warnings=warnings)
                raise


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    run(p.parse_args().out)
