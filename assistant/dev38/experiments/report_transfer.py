"""Account for all three fresh servers before opening the second reference file."""
import argparse
import json
from pathlib import Path

from eventlab.triage import ReviewEngine, feed, eligible
from .analyze_roles import audit, check, targets
from .corpus import data, inputs
from .record import cost, fingerprint
from .report_roles import read, summarize_round, verify_host
from .run_transfer import DIGEST, FORMATS, POLICIES, SESSIONS, plan
from .warm_effect import match

LABELS = "71621596afdc0c0a122c522d171e91bf11edd156e272bf9fbf5be1b240c26e1a"


def verify_run(rows, name, slots, streams):
    header, end = rows[0], rows[-1]
    check(header["kind"] == "host" and end["kind"] == "complete" and not end["warnings"], "unfinished run")
    verify_host(header["host"], slots, "llama3.1:8b")
    check(header["input_sha256"] == DIGEST and header["temperature"] == 0 and header["schema"]
          and header["max_tokens"] == 256 and header["gap"] == 30 and header["rounds"] == 1
          and header["protocol"] == name and header["warm_protocol"] == "index", "wrong conditions")
    warmup = ReviewEngine("each", "物流", protocol="index")
    warmup.arrive(feed(["请物流负责人核对订单。"])[0])
    job = warmup.take(0)
    w, = rows[1]["attempts"]
    check(rows[1]["kind"] == "warmup" and w["input_sha256"] == fingerprint(job.messages())
          and w["schema_sha256"] == fingerprint(job.response_schema()), "warmup drift")
    check(rows[2]["runner_parallel"] == end["runner_parallel"] == [slots], "unexpected slot count")
    residency = rows[2]["resident"]
    points = [r for r in rows if r["kind"] == "checkpoint"]
    check(residency["size"] == residency["size_vram"] and all(t["resident"] == residency for t in points)
          and [t["case"] for t in points] == list(range(6)), "incomplete GPU evidence")
    calls = [a for r in rows for a in r.get("attempts", [])]
    bill = cost(calls)
    check(len(calls) == end["calls"] <= 666 and not bill["failed"] and not bill["missing"]
          and all(a["finish_reason"] == "stop" for a in calls), "missing usage or failed call")
    trials = [r for r in rows if r["kind"] == "trial"]
    check([(r["case"], r["policy"], r["protocol"]) for r in trials] ==
          [(i, m, p) for i in range(6) for m, p in plan(i, name == "reverse")], "missing trial or wrong order")
    check(len(trials) == 61 and sum(t["policy"] == "idle" for t in trials) == 1, "unexpected grid")
    for t in trials:
        s = streams[t["case"] // 2]
        check(t["repeat"] == 0 and not t["invalid"], "invalid or duplicate trial")
        texts = [] if t["policy"] == "idle" else s["messages"]
        audit(t, texts, s["profiles"][t["case"] % 2], 30, slots, t["protocol"], True)
    return trials, bill


def compare_calls(a, b):
    result = {}
    for fmt in FORMATS:
        result[fmt] = {}
        for method in POLICIES:
            left, right = [[t for t in group if t["protocol"] == fmt and t["policy"] == method]
                           for group in (a, b)]
            x, y = [{(t["case"], n["key"]) for t in group for n in t["alerts"]} for group in (left, right)]
            result[fmt][method] = dict(flips=len(x ^ y), **match(left, right))
    return result


def build(root):
    streams, digest = inputs(root / "inputs.json")
    check(digest == DIGEST, "different transfer observations")
    sessions, trials = {}, {}
    model = None
    for name, slots in SESSIONS:
        rows, sha = read(root / (name + ".jsonl"))
        trials[name], bill = verify_run(rows, name, slots, streams)
        host = rows[0]["host"]
        backend = [host["version"], host["sha256"], host["before"]["gpu"], rows[0]["clock"]]
        if model is None:
            model = backend
        check(backend == model, "runtime conditions differ")
        points = [t["sample"] for t in rows if t["kind"] == "checkpoint"]
        sessions[name] = dict(slots=slots, sha256=sha, all_calls=bill, elapsed_s=rows[-1]["elapsed_s"],
                              warmup=cost(rows[1]["attempts"]), min_ram=min(t["available_mib"] for t in points),
                              max_temp=max(t["temp_c"] for t in points), residency=rows[2]["resident"])
    # No reference data is needed for the structural audit above.
    labels, answer_hash = data(root / "truth.json")
    check(answer_hash == LABELS and len(labels) == len(streams), "different transfer labels")
    lookup = [s for entry, pair in zip(streams, labels) for s in targets(entry["messages"], pair)]
    for key, group in trials.items():
        for fmt in FORMATS:
            selected = [r for r in group if r["protocol"] == fmt and r["policy"] != "idle"]
            summary = summarize_round(selected, streams, lookup, labels, 30, POLICIES)
            sessions[key][fmt] = summary
        sessions[key]["idle"] = cost(next(r["attempts"] for r in group if r["policy"] == "idle"))
    gates = {}
    for policy in ("screen", "one", "two"):
        hit = other = 0
        for i, need in enumerate(lookup):
            s = streams[i // 2]
            for j, text in enumerate(s["messages"]):
                if eligible(policy, text, s["profiles"][i % 2]):
                    hit += j in need
                    other += j not in need
        gates[policy] = dict(admitted_tp=hit, admitted_negatives=other)
    return dict(backend=model, input_sha256=digest, truth_sha256=answer_hash,
                expected=sum(map(len, lookup)), gates=gates, sessions=sessions,
                restart=compare_calls(trials["forward"], trials["reverse"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    dest = parser.add_mutually_exclusive_group()
    dest.add_argument("--out", type=Path)
    dest.add_argument("--check", type=Path)
    args = parser.parse_args()
    report = build(args.root)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, ensure_ascii=False, sort_keys=True, allow_nan=False)
            f.write("\n")
    if args.check:
        check(json.loads(args.check.read_text(encoding="utf-8")) == report, "summary mismatch")
    print(report["expected"], report["gates"])
    print("process format method TP FP FN timely both calls tokens saved joint")
    for name, record in report["sessions"].items():
        for fmt in FORMATS:
            for m, v in record[fmt].items():
                print(name, fmt, m, *(v[k] for k in ("tp", "fp", "fn", "timely", "correct_both",
                                                     "calls", "known", "saving", "meets_joint_check")))
