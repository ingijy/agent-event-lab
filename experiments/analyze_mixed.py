"""Decode and account for complete mixed runs. Never send benchmark inputs to a network service."""
import argparse
import json
from pathlib import Path

from eventlab.domain import HOT
from .analyze_guard import distribution
from .analyze_roles import check, targets
from .corpus import data
from .mixed import Mixed
from .record import cost
from .report_roles import read, verify_host
from .run_joint import recover
from .run_mixed import LIMIT, SOURCE, prepare, schedule

TRUTH = {
    "example": ("experiments/example-answers.json", "3b5292fedc3e787ea33bb081a049dd10e2a34e9c9632fbffe65a0a5dbeb42de0"),
    "06": ("../role-check/truth.json", "0b8c6eac5bbba99d2caaf33d10503e658e134a806dd589de5e4acb2395d9a445"),
    "10": ("../transfer-2/truth.json", "71621596afdc0c0a122c522d171e91bf11edd156e272bf9fbf5be1b240c26e1a"),
}
EXPECTED = {"gate": (130, "集合地点为北门"), "urgent": (180, "@我 样机演示提前，请到场"), "case": (780, HOT)}
ASPECTS = ("group", "updated", "empty", "chat")


def laws(root, sources):
    labels = {}
    for name in sources:
        file, digest = TRUTH[name]
        truth, actual = data(root / file)
        check(actual == digest, "unexpected truth")
        labels[name] = [need for sample, roles in zip(sources[name], truth, strict=True)
                        for need in targets(sample["messages"], roles)]
    return labels


def verify_bill(row, run, group, *, rule_only=False):
    parts = {k: [] for k in ASPECTS}
    reviewed, signatures = [], {}
    for c, a in zip(run["calls"], row["attempts"], strict=True):
        check(c["end"] >= c["start"] >= c["ready"] and a["end_ms"] >= a["start_ms"] >= a["ready"]
              and a["finish_reason"] == "stop" and len(a["usage"]) == 2 and 0 < a["usage"][0] < 4096
              and all(type(v) is int and v >= 0 for v in a["usage"]), "incomplete decision")
        keys = a["keys"]
        if c["kind"] == "chat":
            key = "chat"
        elif all(k in group for k in keys):
            key = "group"
            check(c["cards"] == len(keys), "semantic task is not selectable")
            reviewed.extend(keys)
        else:
            check(c["kind"] == "event" and len(keys) == 1 and c["cards"] in (0, 1), "unexpected task")
            key = "updated" if c["cards"] else "empty"
        parts[key].append(a)
        sig = (a["input_sha256"], a.get("schema_sha256"))
        check(sig not in signatures, "unexpected duplicate prompt")
        signatures[sig] = a["text"]
    expected = list(group)
    excluded = run["excluded"]
    accounted = reviewed
    if rule_only:
        check(row.get("factor") == "E" and row["arm"] == "filter" and not parts["group"],
              "unexpected group review in rule-only control")
        accounted = [r["key"].removeprefix("group/") for r in run["notifications"]
                     if r["key"].startswith("group/") and r["route"] == "rule"]
    check(sorted(accounted + excluded) == sorted(expected), "missing or repeated group item")
    arm = row["arm"]
    check((arm == "filter" or not excluded) and len(parts["chat"]) == 2
          and len(parts["empty"]) == (11 if arm == "raw" else 0)
          and len(parts["updated"]) == (0 if arm in ("local", "filter") else 3), "wrong scope")
    return parts, signatures


def evaluate(row, events, role, need, *, admit=None, subject=None, rule_only=False):
    arm = row["arm"]
    slots = 2 if admit else 1
    check(1 <= row["peak_client"] <= slots and not row["error"] and not row["run"]["invalid"], "invalid trial")
    observer = Mixed(arm, role, slots=slots) if subject is None else subject
    run = recover(row, events, observer=observer, admit=admit)
    if admit:
        # Model calls are stored in publication order, not the order workers started.
        by_ticket = {a["ticket"]: a for a in row["attempts"]}
        row = dict(row, attempts=[by_ticket[t[2]] for t in row["timeline"] if t[0] == "finish"])
    group = {e.key: e for e in events if e.source == "group"}
    parts, signatures = verify_bill(row, run, group, rule_only=rule_only)
    chosen, alerts = {}, {}
    wrong = 0
    for n in run["notifications"]:
        key = n["key"]
        if key.startswith("group/"):
            e = group[key.removeprefix("group/")]
            i = int(e.key.removeprefix("m-"))
            check(n["display"] == n["text"] == e.value and n["at"] >= e.at and i not in chosen,
                  "unexpected group delivery")
            chosen[i] = n["at"] - e.at
        elif (key in EXPECTED and n["text"] == EXPECTED[key][1] and n["at"] >= EXPECTED[key][0]
              and key not in alerts):
            delay = n["at"] - EXPECTED[key][0]
            fresh = key != "case" or n["at"] <= 1080
            check((n["display"] == n["text"]) == fresh, "expired message not qualified")
            alerts[key] = dict(delay=delay, fresh=fresh, in_time=delay <= 1500)
        else:
            wrong += 1
    chats = {c["at"]: c for c in run["chats"]}
    check(len(run["chats"]) == 5 and set(chats) == {155, 190, 590, 1000, 2090}, "wrong user turns")
    direct, turns = [chats[t] for t in (155, 190, 1000)], [chats[t] for t in (590, 2090)]
    check(all(c.get("route") == "state" for c in direct) and not any(c.get("route") for c in turns),
          "different response contract")
    facts = [direct[0]["answer"] == "集合地点为北门。", EXPECTED["urgent"][1] in direct[1]["answer"],
             "33.5（980 ms）" in direct[2]["answer"] and HOT in direct[2]["answer"]]
    correct = [q["answer"].strip() == target for q, target in zip(turns, ("49", "53"))]
    return dict(parts=parts, signatures=signatures, n=len(group), need=need, chosen=chosen, alerts=alerts,
                first=[q["first"] for q in turns],
                wrong=wrong, facts=facts, direct=[q["done"] for q in direct], correct=correct,
                wait=[q["wait"] for q in turns], done=[q["done"] for q in turns],
                peak=run["max_pending"], excluded={int(k[2:]) for k in run["excluded"]})


def summarize(trials):
    bill = {k: cost([a for t in trials for a in t["parts"][k]]) for k in ASPECTS}
    total = cost([a for t in trials for jobs in t["parts"].values() for a in jobs])
    tp = sum(len(t["need"].intersection(t["chosen"])) for t in trials)
    fp = sum(len(t["chosen"].keys() - t["need"]) for t in trials)
    positives = sum(len(t["need"]) for t in trials)
    n = sum(t["n"] for t in trials)
    delays = [dt for t in trials for i, dt in t["chosen"].items() if i in t["need"]]
    contrasts = [(a, b, j) for a, b in zip(trials[::2], trials[1::2], strict=True)
                 for j in a["need"] ^ b["need"]]
    both = sum(all((j in x["chosen"]) == (j in x["need"]) for x in (a, b)) for a, b, j in contrasts)
    group = dict(n=n, positives=positives, tp=tp, fn=positives-tp, fp=fp, negatives=n-positives,
                 precision=round(tp/(tp+fp), 5) if tp+fp else None,
                 alert_false_rate=round(fp/(n-positives), 5) if n > positives else None,
                 miss_rate=round((positives-tp)/positives, 5) if positives else None,
                 blocked_positive=sum(len(t["need"] & t["excluded"]) for t in trials),
                 in_time=sum(dt <= 1500 for dt in delays), correct_delay=distribution(delays),
                 contrasts=len(contrasts), both=both)
    items = [item for t in trials for item in t["alerts"].values()]
    timing = dict(expected=len(EXPECTED)*len(trials), wrong=sum(t["wrong"] for t in trials),
                  missing=len(EXPECTED)*len(trials)-len(items), qualified=sum(not n["fresh"] for n in items),
                  in_time=sum(n["in_time"] for n in items),
                  fresh_in_time=sum(n["fresh"] and n["in_time"] for n in items),
                  deliveries=[{k: t["alerts"].get(k) for k in EXPECTED} for t in trials])
    user = dict(exact=sum(sum(t["correct"]) for t in trials), facts=sum(sum(t["facts"]) for t in trials),
                **{k: distribution([v for t in trials for v in t[k]]) for k in ("wait", "done", "direct")})
    return dict(parts=bill, total=total, group=group, timing=timing, user=user,
                max_pending=max(t["peak"] for t in trials))


def contrast(item, ref):
    a, b = item["group"], ref["group"]
    c, d = item["timing"], ref["timing"]
    e, f = item["user"], ref["user"]
    no_worse = (a["fn"] <= b["fn"] and a["fp"] <= b["fp"] and a["in_time"] >= b["in_time"]
                and c["fresh_in_time"] >= d["fresh_in_time"] and c["wrong"] <= d["wrong"]
                and c["missing"] <= d["missing"] and e["facts"] >= f["facts"] and e["exact"] >= f["exact"])
    actual, baseline = item["total"]["known"], ref["total"]["known"]
    return dict(savings=round(1-actual/baseline, 6), counts_no_worse=no_worse,
                meets_count_and_cost=bool(no_worse and 5 * actual <= baseline))


def report(trials):
    methods = {name: summarize(items) for name, items in trials.items()}
    for item in methods.values():
        item["relative"] = {b: contrast(item, methods[b]) for b in ("raw", "change")}
    matches = []
    for t, p in zip(trials["window"], trials["priority"], strict=True):
        a, b = t["signatures"], p["signatures"]
        matches.append(dict(same_inputs=a.keys() == b.keys(), common=len(a.keys() & b.keys()),
                            different_outputs=sum(a[s] != b[s] for s in a.keys() & b.keys())))
    return dict(methods=methods, priority_pairs=matches)


def analyze(path, root, *, codec=False):
    rows, sha = read(path)
    start, end = rows[0], rows[-1]
    mode = start["mode"]
    sources = prepare(mode, root)
    if codec:
        from .codec import EncodingTrial, LIMITS, schedule as codec_jobs
        from .codec_metrics import describe, report as paired_report
        jobs, limits = list(codec_jobs(sources)), LIMITS
    else:
        jobs, limits = [(*item, "vote") for item in schedule(sources)], LIMIT
    check([r["kind"] for r in rows] == ["host", "warmup"] + ["sample", "trial"]*len(jobs) + ["complete"],
          "partial mixed session")
    verify_host(start["host"], 1, "llama3.1:8b")
    check(mode in limits and start["inputs"] == {k: SOURCE[k][1] for k in sources}
          and start["protocol"] == ("codec" if codec else "vote") and start["temperature"] == 0 and start["schema"]
          and start["max_tokens"] == 256 and not end["warnings"] and end["runner_parallel"] == [1], "conditions")
    bill = cost([a for r in rows for a in r.get("attempts", [])])
    check(not bill["failed"] and not bill["missing"] and bill["calls"] == end["calls"] <= limits[mode]
          and len(rows[1]["attempts"]) == 1 and rows[1]["attempts"][0]["finish_reason"] == "stop", "cost")
    truth = laws(root, sources)
    trials = {d: {} for d in sources}
    samples = rows[2:-1:2]
    for (d, i, arm, role, events, fmt), sample, row in zip(jobs, samples, rows[3:-1:2], strict=True):
        check(all((r["dataset"], r["case"], r["arm"]) == (d, i, arm) for r in (sample, row)), "unpaired")
        check(sample["valid"] and sample["runner_parallel"] == [1] and sample["resident"] == samples[0]["resident"]
              and sample["resident"]["size"] == sample["resident"]["size_vram"], "residency")
        check(all(r.get("encoding", None if codec else "vote") == fmt for r in (row, sample)), "wrong contract")
        subject = EncodingTrial(arm, role, fmt) if codec else None
        record = evaluate(row, events, role, truth[d][i], subject=subject)
        if codec:
            record.update(describe(row))
        trials[d].setdefault((arm, fmt) if codec else arm, []).append(record)
    return dict(sha256=sha, model=start["host"]["sha256"], mode=mode, inputs=start["inputs"], elapsed=end["elapsed"],
                max_temp=max(x["sample"]["temp_c"] for x in samples),
                min_memory=min(x["sample"]["available_mib"] for x in samples),
                total=bill, warmup=cost(rows[1]["attempts"]),
                datasets={d: paired_report(x) if codec else report(x) for d, x in trials.items()})


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    p.add_argument("--codec", action="store_true")
    p.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    g = p.add_mutually_exclusive_group()
    g.add_argument("--check", type=Path)
    g.add_argument("--out", type=Path)
    args = p.parse_args()
    result = analyze(args.source, args.root, codec=args.codec)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2)
            f.write("\n")
    if args.check:
        check(result == json.loads(args.check.read_text(encoding="utf-8")), "mixed summary differs")
    print(result["total"])
    if args.codec:
        print("set protocol method tokens tp fp fn timely service_p50 chat_p95 same_protocol_saving")
        for d, r in result["datasets"].items():
            for fmt, methods in r["methods"].items():
                for name, m in methods.items():
                    print(d, fmt, name, m["total"]["known"], *(m["group"][x] for x in ("tp", "fp", "fn", "in_time")),
                          m["occupancy"]["p50"], m["user"]["done"]["p95"], m["relative"]["savings"])
        raise SystemExit(0)
    print("set method tokens tp fp fn timely fresh_on_time chat_p95 raw_saving change_saving")
    for d, r in result["datasets"].items():
        for k, m in r["methods"].items():
            print(d, k, m["total"]["known"], *(m["group"][x] for x in ("tp", "fp", "fn", "in_time")),
                  m["timing"]["fresh_in_time"], m["user"]["done"]["p95"],
                  *(m["relative"][b]["savings"] for b in ("raw", "change")))
