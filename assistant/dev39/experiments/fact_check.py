"""Matched closed and open foreground queries. Only the state read option changes."""
import argparse
import json
from pathlib import Path
import time

from eventlab.cli import fingerprint
from eventlab.domain import Event
from eventlab.feeds import stream
from eventlab.model import LocalModel
from eventlab.runtime import Engine, drive
from eventlab.scoring import percentile
from .analyze_roles import check
from .foreground import fixed_queries
from .host import session, current_model
from .record import Meter, cost, write_line
from .run_roles import sample, warm

WORK = "请把“辛苦了”改写得更正式一点。"
EXPECTED = ("集合地点为东门", "集合地点为西门", "地点尚未确认", "集合地点有冲突，请核实",
            "@我 今晚八点前请核对报价", "未检查其他消息", "探头数据已过期", "未收到探头数据",
            "@我 样机演示提前，请到场", "@我 样机演示提前，请到场")


def inputs(i):
    if i < 8:
        state, question = fixed_queries()[i]
        return state, [Event(190, "chat", "q", 1, question)]
    events = stream("flood", burst=(8, 5000)[i - 8], duplicate=0)
    events.append(Event(120, "chat", "task", 1, WORK))
    return [], sorted(events, key=lambda e: e.at)


def order():
    for repeat in (0, 1):
        for i in range(len(EXPECTED)):
            for enabled in ((True, False) if (i + repeat) % 2 else (False, True)):
                yield repeat, i, enabled


def trial(provider, i, enabled, f, repeat):
    state, events = inputs(i)
    engine = Engine("hybrid", facts=enabled)
    for event in state:
        engine.state.apply(event)
    meter = Meter(provider)
    try:
        result = drive(events, meter, engine, max_calls=4 if i >= 8 else 1)
    except Exception as exc:
        write_line(f, kind="abort", case=i, error=type(exc).__name__, **meter.evidence())
        raise
    write_line(f, kind="test", repeat=repeat, case=i, facts=enabled, input_sha256=fingerprint(state + events),
               chats=result["chats"], receipts=result["calls"], alerts=result["notifications"],
               digests=result["digests"], invalid=result["invalid"], **meter.evidence())


def run(path):
    if path.exists():
        raise FileExistsError(path)
    name = "llama3.1:8b"
    with session(name) as (port, info, proc, warnings):
        provider = LocalModel(name, port, timeout=60, structured=True)
        with path.open("x", encoding="utf-8", newline="\n") as f:
            write_line(f, kind="host", host=info, clock=vars(time.get_clock_info("perf_counter")))
            warm(provider, f, "index")
            for r, i, enabled in order():
                trial(provider, i, enabled, f, r)
                if warnings:
                    raise RuntimeError("truncation")
                if i in (7, 9) and enabled == bool((i + r + 1) % 2):
                    write_line(f, kind="sample", usage=sample(proc, "cuda"),
                               resident=current_model(port, info["sha256"]))
            write_line(f, kind="complete", warnings=warnings, runner_parallel=info["runner_parallel"])


def summary(path):
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
    check(rows[-1]["kind"] == "complete" and not rows[-1]["warnings"] and rows[-1]["runner_parallel"] == [1],
          "incomplete run")
    tests = [r for r in rows if r["kind"] == "test"]
    check([(r["repeat"], r["case"], r["facts"]) for r in tests] == list(order()), "incomplete grid")
    calls = [a for t in rows for a in t.get("attempts", [])]
    check(len(calls) <= 150 and all(a["usage"] and a["finish_reason"] == "stop" for a in calls),
          "incomplete or over budget")
    print("including warmup", cost(calls))
    for r in tests:
        i = r["case"]
        state, events = inputs(i)
        check(fingerprint(state + events) == r["input_sha256"] and not r["invalid"], "trial failed")
        check(len(r["attempts"]) == len(r["receipts"]) and r["peak_client"] <= 1, "invalid accounting")
        check([a["usage"] for a in r["attempts"]] == [c["usage"] for c in r["receipts"]], "usage changed")
        q, = [c for c in r["chats"] if c["at"] == 190]
        check((q.get("route") == "state") == r["facts"] and q["done"] >= q["wait"] >= 0, "wrong routing")
        if i >= 8:
            open_q, = [c for c in r["chats"] if c["at"] == 120]
            check(open_q["question"] == WORK and not open_q.get("route") and open_q["answer"], "lost open chat")
        r["hit"] = EXPECTED[i] in q["answer"]
        r["done"] = q["done"]
        r["busy"] = any(c["start"] <= 190 < c["end"] for c in r["receipts"])
    report = {}
    for flood in (False, True):
        for enabled in (False, True):
            group = [r for r in tests if (r["case"] >= 8) == flood and r["facts"] == enabled]
            times = [t["done"] for t in group]
            stat = dict(n=len(times), literal=sum(t["hit"] for t in group), busy=sum(t["busy"] for t in group),
                        alerts=sum(len(t["alerts"]) for t in group), p50=percentile(times, .5),
                        p95=percentile(times, .95), **cost([a for t in group for a in t["attempts"]]))
            report[flood, enabled] = stat
            print("flood", flood, "state reads", enabled, stat)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.run:
        run(args.path)
    summary(args.path)
