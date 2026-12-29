"""Reconstruct the clock; pair by experimental input, never by order of completion."""
import argparse
import json
from pathlib import Path
import re

from eventlab.cli import fingerprint
from eventlab.scoring import percentile
from .analyze_roles import check
from .guard import CASES, ORDER, Guard, plan, planned
from .record import cost
from .report_roles import read, verify_host
from .run_guard import MAX_CALLS, unpack
from .run_joint import recover


def distribution(values):
    vals = [v for v in values if v is not None]
    return dict(n=len(vals), mean=round(sum(vals)/len(vals), 2) if vals else None,
                p50=percentile(vals, .5), p95=percentile(vals, .95), maximum=max(vals, default=None))


def inspect(row):
    arm, index = row["arm"], row["index"]
    cases, lanes = plan(index >= 3)
    packets = planned(lanes)
    check(not row["error"] and row["planned_sha256"] == fingerprint(packets), "plan or block failure")
    events = unpack(packets, row["stamps"])
    ingress = row["ingress"]
    check(ingress["complete"] and not ingress["rejected"] and ingress["peak"] <= 256
          and ingress["accepted"] == ingress["consumed"] == len(events), "intake loss")
    run = recover(row, events, observer=Guard(arm))
    calls = run["calls"]
    attempts = row["attempts"]
    check(len(calls) == CASES*2 and row["peak_client"] == 1 and not run["invalid"]
          and len(run["holds"]) == CASES, "not all expected jobs were reviewed")
    for c, a in zip(calls, attempts, strict=True):
        check(c["end"] >= c["start"] >= c["ready"] and a["end_ms"] >= a["start_ms"] >= a["ready"]
              and a["finish_reason"] == "stop" and len(a["usage"]) == 2 and 0 < a["usage"][0] < 4096
              and all(type(v) is int and v >= 0 for v in a["usage"]), "partial attempt")
    digests = {a["keys"][0]: (c, a) for c, a in zip(calls, attempts) if c["kind"] == "digest"}
    check(len(digests) == CASES, "missing summary prompts")
    targets = [e for e in events if e.source == "organizer" or e.key == "math"]
    targets.sort(key=lambda e: e.issued)
    foreground = {(c["ready"], c["kind"]): (c, a) for c, a in zip(calls, attempts) if c["kind"] != "digest"}
    check(len(foreground) == len(targets) == CASES, "missing or ambiguous foreground")
    reads = [c for c in run["chats"] if c.get("route") == "state"]
    check(len(reads) == 2 * CASES and len(run["chats"]) == 5 * CASES // 2, "missing answers")
    ages = []
    for c in reads:
        match = re.search(r"最近探头读数为 25\.0（(\d+) ms）", c["answer"])
        if match:
            age = c["at"] + c["done"] - int(match[1])
            check(0 <= age <= 100, "claim based on future or stale sample")
            ages.append(age)
    holds = {h["ready"]: h for h in run["holds"]}
    found, paired = 0, []
    for i, ((kind, recent, offset), e) in enumerate(zip(cases, targets, strict=True)):
        d, da = digests[f"post{i}-0"]
        check(da["keys"] == [f"post{i}-{j}" for j in range(8)], "changed summary membership")
        c, a = foreground[e.at, kind]
        hold = holds[d["ready"]]
        check(d["start"] >= d["ready"] + hold["delay"], "premature start")
        blocked = d["start"] <= e.at < d["end"]
        # Neither an empty model selection nor a stale substituted answer is a success.
        if kind == "event":
            good = any(n["at"] == c["end"] and n["key"] == "gate"
                       and n["display"] == "集合地点为" + e.value for n in run["notifications"])
            found += good
            delivered = good
        else:
            answer, = [q for q in run["chats"] if q["at"] == e.at and not q.get("route")]
            check(answer["done"] == c["end"] - e.at and answer["question"] == e.value, "answer clock")
            delivered = True
            good = answer["answer"].strip() == str(53 + i) and not answer["substituted"]
        summary = next((x for x in run["digests"] if x["at"] == d["end"]), None)
        paired.append(dict(case=i, kind=kind, offset=offset, recent=recent, actual_recent=hold["recent"],
                           aligned=recent == (offset < 700), held=hold["delay"], blocked=blocked, good=good,
                           queue=c["start"]-e.at, done=c["end"]-e.at if delivered else None,
                           from_plan=c["end"]-e.issued if delivered else None,
                           digest=d["end"]-d["ready"] if summary else None,
                           late_start=d["start"]-d["ready"], arrival=e.at-e.issued,
                           tokens=sum(a["usage"]) + sum(da["usage"]),
                           inputs=(a["input_sha256"], da["input_sha256"], a.get("schema_sha256")),
                           replies=(a["text"], da["text"])))
    meta = dict(index=index, arm=arm, **cost(attempts), duration_ms=row["elapsed_ms"],
                wrong_pushes=len(run["notifications"])-found, peaks=[ingress["peak"], run["peak_waiting"]],
                drift=distribution([e.at-e.issued for e in events]),
                read_delay=distribution([c["done"] for c in reads]), fresh_reads=len(ages),
                read_age=distribution(ages), clock_inversions=sum(x["recent"] != x["actual_recent"] for x in paired))
    return paired, meta


def summarize(items):
    return dict(count=len(items), good=sum(x["good"] for x in items),
                in_time=sum(x["good"] and x["done"] <= 1500 for x in items),
                delays=sum(x["held"] for x in items), blocked=sum(x["blocked"] for x in items),
                tokens=sum(x["tokens"] for x in items),
                **{k: distribution([x[k] for x in items]) for k in
                   ("queue", "done", "from_plan", "digest", "arrival", "late_start")})


def compare(records):
    summaries = {}
    comparison = []
    for arm in "AFG":
        data = records[arm]
        summaries[arm] = {
            "all": summarize(data),
            **{kind: summarize([x for x in data if x["kind"] == kind]) for kind in ("chat", "event")},
            "aligned": summarize([x for x in data if x["aligned"]]),
            "inverse": summarize([x for x in data if not x["aligned"]]),
        }
    for a, f, g in zip(*(records[arm] for arm in "AFG"), strict=True):
        group = a, f, g
        check(all((x["case"], x["kind"], x["offset"], x["recent"]) ==
                  (a["case"], a["kind"], a["offset"], a["recent"]) for x in group), "different cases")
        comparison.append(dict(direction="forward" if len(comparison) < CASES else "reverse",
                               **{k: a[k] for k in ("case", "kind", "recent", "aligned", "offset")},
                               same_input=len({x["inputs"] for x in group}) == 1,
                               same_reply=[len({x["replies"][j] for x in group}) == 1 for j in (0, 1)],
                               **{k: [x[k] for x in group] for k in ("done", "good", "digest", "blocked")}))
    return summaries, comparison


def analyze(path):
    rows, sha = read(path)
    check([r["kind"] for r in rows if r["kind"] != "sample"] ==
          ["host", "warmup"] + ["trial"]*len(ORDER) + ["complete"], "incomplete evidence")
    start, end = rows[0], rows[-1]
    verify_host(start["host"], 1, "llama3.1:8b")
    check(not end["warnings"] and start["order"] == ORDER and start["temperature"] == 0 and start["schema"]
          and start["max_tokens"] == 256 and end["runner_parallel"] == [1], "conditions")
    samples = [r for r in rows if r["kind"] == "sample"]
    check(samples and samples[0]["index"] == -1 and all(s["valid"] and s["runner_parallel"] == [1]
          and s["resident"]["size_vram"] == s["resident"]["size"] and s["resident"] == samples[0]["resident"]
          for s in samples), "residency")
    check(all(b["wall_s"] >= a["wall_s"] for a, b in zip(samples, samples[1:]))
          and all(any(s["index"] == i and "ingress" not in s for s in samples)
                  for i in range(len(ORDER))), "missing or unsorted checkpoints")
    bill = cost([a for r in rows for a in r.get("attempts", [])])
    check(not bill["failed"] and not bill["missing"] and len(rows[1]["attempts"]) == 1
          and rows[1]["attempts"][0]["finish_reason"] == "stop"
          and bill["calls"] == end["calls"] <= MAX_CALLS*len(ORDER)+1, "partial bill")
    blocks, records = [], {k: [] for k in "AFG"}
    for i, row in enumerate(r for r in rows if r["kind"] == "trial"):
        check(row["index"] == i and row["arm"] == ORDER[i], "unexpected order")
        data, meta = inspect(row)
        records[row["arm"]].extend(data)
        blocks.append(meta)
    stats, comparison = compare(records)
    points = [s["sample"] for s in samples]
    resources = {"count": len(points)}
    for k in ("client_rss_mib", "ollama_rss_mib", "free_mib", "temp_c", "available_mib", "cpu_total_pct",
              "client_cpu_s", "ollama_cpu_s"):
        series = [p[k] for p in points]
        resources[k] = [series[0], min(series), max(series), series[-1]]
    return dict(sha256=sha, elapsed=end["elapsed"], resources=resources, total=bill,
                warmup=cost(rows[1]["attempts"]), blocks=blocks, arms=stats, comparisons=comparison)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--check", type=Path)
    g.add_argument("--out", type=Path)
    args = p.parse_args()
    result = analyze(args.source)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2)
            f.write("\n")
    if args.check:
        check(result == json.loads(args.check.read_text(encoding="utf-8")), "summary differs")
    print(result["total"], result["resources"])
    print("exact prompt matches", sum(r["same_input"] for r in result["comparisons"]), "/", len(result["comparisons"]))
    for arm, groups in result["arms"].items():
        for key, item in groups.items():
            print(arm, key, item["good"], item["blocked"], item["tokens"], item["done"], item["digest"]["p95"])
