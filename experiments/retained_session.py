"""Post-hoc allocation measurement in a fresh process. Never touch the running session."""
import argparse
import gc
import json
from pathlib import Path
import sys
import tracemalloc

from .analyze_continuous import check_session
from .analyze_roles import check
from .report_roles import read
from .run_continuous import Tracker, counts, ordered, plan
from .run_guard import unpack
from .run_joint import recover


def retained(path):
    rows, digest = read(path)
    session = check_session(rows)
    row = rows[-3]
    planned = ordered(plan(session["periods"]))
    sizes = {}
    def sample(name):
        gc.collect()
        sizes[name] = tracemalloc.get_traced_memory()[0]

    if tracemalloc.is_tracing():
        raise RuntimeError("use a fresh untraced Python process")
    gc.collect()
    tracemalloc.start(1)
    try:
        events = unpack(planned, row["stamps"])
        owner = Tracker()
        recover(row, events, observer=owner)
        check(owner.timeline == row["timeline"] and owner.arrivals == events
              and counts(owner.inner) == row["final"], "reconstruction changed trace")
        del events
        sample("all")
        owner.timeline.clear()
        sample("without_timeline")
        owner.arrivals.clear()
        sample("without_arrivals")
        owner.inner.out.clear()
        sample("state")
        del owner
        sample("released")
    finally:
        tracemalloc.stop()
    return dict(source_sha256=digest, python=sys.version.split()[0], events=len(planned),
                actions=len(row["timeline"]), final=row["final"], live_python_bytes=sizes)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    result = retained(args.source)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, indent=2, allow_nan=False)
            f.write("\n")
    print(result)
