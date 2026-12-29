"""Rebuild all single-host, two-slot decisions, then pair comparable requests."""
import argparse
import json
from pathlib import Path

from .analyze_guard import distribution
from .analyze_mixed import evaluate, laws, summarize
from .analyze_roles import check
from .mixed import Mixed
from .record import cost
from .report_roles import read, verify_host
from .run_joint import recover
from .run_mixed import SOURCE, prepare
from .run_reserve import CONDITIONS, LIMIT, gate, schedule


def check_intervals(row, policy):
    # Provider-side intervals on one per-block monotonic clock. Keep model execution
    # distinct from the time through the owner's delivery and bookkeeping.
    work = row["attempts"]
    peak = 0
    for a in work:
        check(0 <= a["ready"] <= a["start_ms"] <= a["end_ms"] <= row["elapsed_ms"]
              and a["finish_reason"] == "stop" and a["usage"] and a["usage"][0] < 4096, "call bounds")
        concurrent = [x for x in work if x["start_ms"] <= a["start_ms"] < x["end_ms"]]
        peak = max(peak, len(concurrent))
        if policy == "chat":
            check(sum(x["kind"] != "chat" for x in concurrent) <= 1, "reserved chat slot occupied")
        if policy == "urgent":
            check(sum(x["keys"][0].startswith("m-") for x in concurrent) <= 1, "two group jobs admitted")
    check(peak == row["peak_client"] and 1 <= peak <= 2, "client peak mismatch")


def interactive(row):
    run = row["run"]
    calls = run["calls"]
    questions = []
    for at, expected in ((590, "49"), (2090, "53")):
        q, = [x for x in run["chats"] if x["at"] == at]
        check(not q.get("route") and not q["substituted"] and q["first"] is not None, "unexpected chat")
        busy = sum(c["start"] <= at < c["end"] and (c["kind"], c["ready"]) != ("chat", at) for c in calls)
        check(0 <= busy <= 2 and q["done"] >= q["wait"] >= 0, "invalid occupancy")
        questions.append(dict(at=at, busy=busy, wait=q["wait"], first=q["first"], done=q["done"],
                              after_start=q["done"] - q["wait"], exact=q["answer"].strip() == expected))
    return questions


def pooled(queries):
    return dict(both_busy=sum(q["busy"] == 2 for q in queries),
                exact=sum(q["exact"] for q in queries),
                **{k: distribution([q[k] for q in queries]) for k in ("wait", "first", "done", "after_start")})


def aggregate(conditions):
    summary = {}
    for (arm, policy), trials in conditions.items():
        questions = [q for t in trials for q in t["questions"]]
        before = conditions[arm, "open"]
        matched = []
        for x, base in zip(trials, before, strict=True):
            a, b = x["signatures"], base["signatures"]
            changed = x["chosen"].keys() ^ base["chosen"].keys()
            matched.append(dict(same_inputs=a.keys() == b.keys(), common=len(a.keys() & b.keys()),
                                different_outputs=sum(a[k] != b[k] for k in a.keys() & b.keys()),
                                changed_deliveries=len(changed),
                                gained=len(x["need"] & (x["chosen"].keys() - base["chosen"].keys())),
                                lost=len(x["need"] & (base["chosen"].keys() - x["chosen"].keys()))))
        metrics = summarize(trials)
        summary[arm+"-"+policy] = dict(**metrics, questions=questions, interactive=pooled(questions),
                                       peak_two=sum(t["parallel"] for t in trials), against_open=matched)
    return summary


def analyze(path, root):
    rows, digest = read(path)
    h, end = rows[0], rows[-1]
    mode = h["mode"]
    check(mode in LIMIT and h["experiment"] == "reserve", "wrong study")
    sources = prepare(mode, root)
    tasks = list(schedule(sources))
    check([r["kind"] for r in rows] == ["host", "warmup"] + ["sample", "trial"]*len(tasks) + ["complete"],
          "incomplete evidence")
    verify_host(h["host"], 2, "llama3.1:8b")
    check(h["inputs"] == {k: SOURCE[k][1] for k in sources}
          and h["protocol"] == "vote" and h["temperature"] == 0 and h["schema"]
          and h["max_tokens"] == 256 and not end["warnings"] and end["runner_parallel"] == [2], "conditions")
    bill = cost([a for r in rows for a in r.get("attempts", [])])
    check(not bill["failed"] and not bill["missing"] and bill["calls"] == end["calls"] <= LIMIT[mode]
          and len(rows[1]["attempts"]) == 1 and rows[1]["attempts"][0]["finish_reason"] == "stop", "cost")
    truth = laws(root, sources)
    groups = {d: {pair: [] for pair in CONDITIONS} for d in sources}
    idle, idle_jobs = [], []
    samples = rows[2:-1:2]
    for spec, point, row in zip(tasks, samples, rows[3:-1:2], strict=True):
        d, i, arm, policy, role, events = spec
        check(all((x["dataset"], x["case"], x["arm"], x["policy"]) == (d, i, arm, policy)
                  for x in (point, row)), "unpaired task")
        check(point["valid"] and point["runner_parallel"] == [2] and point["resident"] == samples[0]["resident"]
              and point["resident"]["size"] == point["resident"]["size_vram"], "placement")
        check_intervals(row, policy)
        if d == "idle":
            result = recover(row, events, observer=Mixed(arm, role, slots=2), admit=gate(policy))
            check(not result["invalid"] and len(result["calls"]) == 2, "idle control missing")
            idle.extend(interactive(row))
            idle_jobs.extend(row["attempts"])
        else:
            result = evaluate(row, events, role, truth[d][i], admit=gate(policy))
            groups[d][arm, policy].append(dict(**result, questions=interactive(row), parallel=row["peak_client"] == 2))
    return dict(sha256=digest, model=h["host"]["sha256"], mode=mode, inputs=h["inputs"], elapsed=end["elapsed"],
                max_temp=max(x["sample"]["temp_c"] for x in samples),
                min_memory=min(x["sample"]["available_mib"] for x in samples), total=bill, warmup=cost(rows[1]["attempts"]),
                idle=dict(**cost(idle_jobs), **pooled(idle)), datasets={d: aggregate(g) for d, g in groups.items()})


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    p.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    g = p.add_mutually_exclusive_group()
    g.add_argument("--check", type=Path)
    g.add_argument("--out", type=Path)
    args = p.parse_args()
    result = analyze(args.source, args.root)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2)
            f.write("\n")
    if args.check:
        check(result == json.loads(args.check.read_text(encoding="utf-8")), "summary mismatch")
    print(result["total"], "idle", result["idle"])
    print("set policy both_busy wait95 first95 done95 timely_group fresh_structured tokens")
    for dataset, items in result["datasets"].items():
        for name, item in items.items():
            q = item["interactive"]
            print(dataset, name, q["both_busy"], q["wait"]["p95"], q["first"]["p95"], q["done"]["p95"],
                  item["group"]["in_time"], item["timing"]["fresh_in_time"], item["total"]["known"])
