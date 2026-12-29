"""Measure retained Python state without preloading a day of input. No external model."""
import argparse
import gc
import json
from pathlib import Path
import subprocess
import sys
import time
import tracemalloc

from eventlab.domain import Event
from eventlab.model import fake
from eventlab.runtime import Engine
from .record import write_line

MARKS = (3600, 21600, 43200, 86400)
SINKS = ("log", "calls", "notifications", "digests", "chats")


class CounterSink:
    """Consume every row synchronously without retaining its payload."""
    def __init__(self):
        self.count = 0

    def append(self, _):
        self.count += 1

    def __len__(self):
        return self.count


def post(i, unique):
    slot = i if unique else i % 128
    version = 1 if unique else 1 + i // 128
    text = ("@我 请检查" if i % 100 == 0 else "进度记录") + str(i) + "。"
    return Event(i * 1000, "group", f"post-{slot}", version, text.ljust(120, "样"))


def tick(engine, at):
    engine.flush(at)
    while engine.pending:
        job = engine.take(at)
        if job:
            engine.finish(job, at, at + 1, fake(job, 1))


def measure(unique, retain, n):
    import psutil

    if n not in MARKS:
        raise ValueError("only predefined scale points are allowed")
    proc = psutil.Process()
    initial_rss = proc.memory_info().rss
    wall, cpu = time.perf_counter(), time.process_time()
    tracemalloc.start(1)
    engine = Engine("rule_first")
    if not retain:
        engine.out.update({key: CounterSink() for key in SINKS})
    samples = []
    for i in range(n):
        e = post(i, unique)
        engine.arrive(e)
        tick(engine, e.at)
        if i + 1 not in MARKS:
            continue
        if i + 1 == n and engine.timer() is not None:
            tick(engine, engine.timer())
        gc.collect()
        live, peak = tracemalloc.get_traced_memory()
        rss = proc.memory_info().rss
        available = psutil.virtual_memory().available
        samples.append(dict(events=i+1, python_bytes=live, peak_bytes=peak, rss_delta=rss-initial_rss,
                            ram_available=available, latest=len(engine.state.latest), cards=len(engine.state.cards),
                            seen=len(engine.seen), digest=len(engine.state.digest),
                            outputs={key: len(engine.out[key]) for key in SINKS},
                            cpu_s=round(time.process_time() - cpu, 3),
                            elapsed_s=round(time.perf_counter() - wall, 3)))
        if available < 1500 * 2**20 or peak >= 300 * 2**20:
            raise RuntimeError("memory stop")
    if engine.pending or engine.timer() is not None or engine.out["invalid"]:
        raise RuntimeError("incomplete replay")
    tracemalloc.stop()
    return dict(unique=unique, retain=retain, samples=samples)


def replay_late(forget):
    """Show an unsafe retention policy on an in-memory copy, never on stored data."""
    engine = Engine("rule_first")
    engine.arrive(Event(0, "group", "x", 2, "已撤销"))
    tick(engine, 0)
    tick(engine, 2000)
    if forget:
        engine.state.latest.pop(("group", "x"))
    engine.arrive(Event(3600000, "group", "x", 1, "@我 请交旧表", issued=0))
    tick(engine, 3600000)
    return len(engine.out["notifications"])


def run(path, n):
    with path.open("x", encoding="utf-8", newline="\n") as f:
        write_line(f, kind="host", n=n, python=sys.version.split()[0], clock="simulated",
                   fake_service_ms=1, retained_late=replay_late(False), forgotten_late=replay_late(True))
        outputs = None
        for unique, retain in ((False, False), (False, True), (True, False), (True, True)):
            cmd = [sys.executable, "-B", "-m", "experiments.endurance", "--n", str(n),
                   "--child", str(int(unique)), str(int(retain))]
            record = json.loads(subprocess.check_output(cmd, timeout=240))
            end = record["samples"][-1]
            if outputs is not None and end["outputs"] != outputs:
                raise RuntimeError("different work across groups")
            outputs = end["outputs"]
            write_line(f, kind="result", **record)
            print(unique, retain, end, flush=True)
        write_line(f, kind="complete")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--n", type=int, choices=MARKS, default=3600)
    action = p.add_mutually_exclusive_group(required=True)
    action.add_argument("--child", nargs=2, type=int, choices=(0, 1))
    action.add_argument("--out", type=Path)
    args = p.parse_args()
    if args.child:
        print(json.dumps(measure(bool(args.child[0]), bool(args.child[1]), args.n)))
    else:
        run(args.out, args.n)
