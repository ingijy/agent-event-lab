"""Post-hoc timing bounds for the fixed five-arm experiment. No rescheduling or model calls."""
import argparse
from collections import Counter
from fractions import Fraction
import json
from pathlib import Path

from .analyze_factors import ROOT, replay
from .analyze_roles import check
from .factors import ARMS, schedule
from .report_roles import read
from .run_joint import clock_bounds
from .run_mixed import prepare

PHASES = ("ready", "worker", "request", "first", "request_end", "published")


def phase(due, call, attempt, high):
    """First checkpoint certain to be late, conservatively rounding in the client's favor."""
    for stage, field in (("ready", "ready"), ("worker", "start")):
        if call[field] > due:
            return stage
    # Dispatch uses floor(ms). A reading in [due, due+1) still scores on time.
    # Each Meter reading has <= 0.001 ms rounding allowance. Compute exact rationals
    # from the recorded decimal values, plus a small allowance on the float origin.
    threshold = due + 1 + Fraction(str(high)) + Fraction(1001, 1_000_000)
    start = Fraction(str(attempt["start_ms"]))
    if start >= threshold:
        return "request"
    # LocalModel's stream timer starts after Meter enters the request, so the
    # interval below can only establish a lower bound on first nonempty content.
    if start + max(0, attempt["first_ms"] - Fraction(1, 2)) >= threshold:
        return "first"
    if Fraction(str(attempt["end_ms"])) >= threshold:
        return "request_end"
    check(call["end"] > due, "delivery not late")
    return "published"


def inspect(row, events, outcome):
    calls, attempts = row["run"]["calls"], row["attempts"]
    _, high = clock_bounds(calls, attempts, row["elapsed_ms"])
    arrivals = {i: e.at for i, e in enumerate(e for e in events if e.source == "group")}
    available = {q["input_sha256"] for q in outcome["parts"]["group"]}
    jobs = {}
    occupied = 0
    for call, attempt in zip(calls, attempts, strict=True):
        if attempt["input_sha256"] not in available:
            continue
        for key in attempt["keys"]:
            i = int(key.removeprefix("m-"))
            check(i not in jobs and call["ready"] >= arrivals[i], "duplicate or premature work")
            jobs[i] = call, attempt, occupied
        occupied += max(0, call["end"] - call["start"] - 1)
    direct = row["factor"] == "E"
    check(set(jobs) == (set() if direct else set(arrivals)-outcome["excluded"]), "different scope")
    counts = Counter()
    for i in outcome["need"]:
        if i in outcome["excluded"]:
            counts["blocked"] += 1
            continue
        delay = outcome["chosen"].get(i)
        if delay is None:
            check(not direct, "missing no-review notification")
            counts["not_selected"] += 1
            continue
        if not direct:
            call, attempt, prior = jobs[i]
            check(call["end"] == arrivals[i]+delay, "model result did not publish at completion")
        if delay <= 1500:
            counts["timely"] += 1
        elif direct:
            counts["direct_late"] += 1
        else:
            due = arrivals[i]+1500
            counts[phase(due, call, attempt, high)] += 1
            if prior > due:
                counts["prior_group_alone"] += 1
    counts["fp"] = len(outcome["chosen"].keys() - outcome["need"])
    return counts


def compute(path, summary, groups, root=ROOT):
    rows, sha = read(path)
    check(sha == summary["sha256"], "trace changed after replay")
    jobs = schedule(prepare(summary["mode"], root))
    result = {}
    for row, (d, i, _, _, events, arm) in zip(rows[3:-1:2], jobs, strict=True):
        check((d, i, arm) == (row["dataset"], row["case"], row["factor"]), "task order")
        counts = result.setdefault(d, {}).setdefault(arm, Counter())
        counts.update(inspect(row, events, groups[d][i][arm]))
    for d, methods in result.items():
        check(set(methods) == set(ARMS), "incomplete factors")
        for arm, counts in methods.items():
            g = summary["datasets"][d]["methods"][arm]["group"]
            late = sum(counts[k] for k in PHASES)
            check(counts["timely"] == g["in_time"] and counts["fp"] == g["fp"]
                  and counts["blocked"] == g["blocked_positive"]
                  and counts["blocked"] + counts["not_selected"] == g["fn"]
                  and counts["timely"] + counts["direct_late"] + late == g["tp"]
                  and counts["prior_group_alone"] <= counts["ready"] + counts["worker"], "unbalanced delays")
            fields = (*PHASES, "direct_late", "prior_group_alone", "blocked", "not_selected", "fp", "timely")
            methods[arm] = dict({k: counts[k] for k in fields}, model_late=late,
                                could_advance_at_most=counts["request_end"]+counts["published"])
    return dict(sha256=sha, datasets=result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    dest = parser.add_mutually_exclusive_group()
    dest.add_argument("--check", type=Path)
    dest.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = compute(args.source, *replay(args.source))
    if args.check:
        check(result == json.loads(args.check.read_bytes()), "deadline report differs")
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as target:
            json.dump(result, target, indent=2, sort_keys=True)
            target.write("\n")
    print("dataset arm blocked not_selected timely model_late", *PHASES, "advance_at_most prior_group_alone")
    for data, items in result["datasets"].items():
        for name, row in sorted(items.items()):
            print(data, name, *(row[k] for k in ("blocked", "not_selected", "timely", "model_late", *PHASES,
                                                 "could_advance_at_most", "prior_group_alone")))
