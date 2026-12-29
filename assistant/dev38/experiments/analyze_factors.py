"""Check the five fixed group paths with no access to the model. No private text in summaries."""
import argparse
from collections import Counter
import json
from pathlib import Path

from eventlab.triage import eligible
from .analyze_guard import distribution
from .analyze_mixed import contrast, evaluate, laws, summarize
from .analyze_roles import check
from .factors import ARMS, Factor, LIMITS, schedule
from .record import cost
from .report_roles import read, verify_host
from .run_mixed import prepare, SOURCE

ROOT = Path(__file__).resolve().parents[1]
PAIRS = ("AB", "CD", "AC", "BD", "EC", "ED")


def inspect(row, events, role, wanted):
    mode = row["factor"]
    subject = Factor(row["arm"], role, mode)
    result = evaluate(row, events, role, wanted, subject=subject, rule_only=mode == "E")
    stream = [e for e in events if e.source == "group"]
    indices = [i for i, e in enumerate(stream) if mode in "AB" or eligible("two", e.value, role)]
    group_calls = result["parts"]["group"]
    check(not subject.unstarted and not subject.buffer
          and result["excluded"] == set(range(len(stream))) - set(indices)
          and all(q["key_format"] == "local-v1" for q in row["attempts"]), "filter or prompt mismatch")
    if mode == "E":
        check(not group_calls and set(result["chosen"]) == set(indices), "missing direct control decision")
    else:
        check([k for a in group_calls for k in a["keys"]] == [stream[i].key for i in indices],
              "selected different messages or reordered them")
        maximum = 1 if mode in "AC" else 8
        check(all(1 <= len(q["keys"]) <= maximum for q in group_calls), "different task size")
    # Count from the delivered keys with one-based labels as a second check.
    selected = [int(r["key"].removeprefix("group/m-"))+1 for r in row["run"]["notifications"] if r["key"].startswith("group/m-")]
    need = {i+1 for i in wanted}
    result["counts"] = Counter(tp=sum(i in need for i in selected), fp=sum(i not in need for i in selected),
                               fn=len(need-set(selected)))
    result["model_chat"] = [(q["input_sha256"], q["text"]) for q in result["parts"]["chat"]]
    result["bill"] = cost(row["attempts"])
    return result


def changes(left, right):
    total = Counter({"gained": 0, "lost": 0, "added_false": 0, "removed_false": 0,
                     "timely_gained": 0, "timely_lost": 0})
    for a, b in zip(left, right, strict=True):
        truth = a["need"]
        check(b["need"] == truth and a["n"] == b["n"], "mismatched scope")
        before, after = set(a["chosen"]), set(b["chosen"])
        delivered = [{i for i, delay in t["chosen"].items() if i in truth and delay <= 1500}
                     for t in (a, b)]
        total.update(gained=len((after-before) & truth), lost=len((before-after) & truth),
                     added_false=len(after-before-truth), removed_false=len(before-after-truth),
                     timely_gained=len(delivered[1]-delivered[0]), timely_lost=len(delivered[0]-delivered[1]))
    return dict(total)


def audit_pairs(pairs):
    matched = flips = changed_answer = 0
    for group in pairs:
        a, b, c, d, e = [group[k] for k in ARMS]
        check(a["excluded"] == b["excluded"] == set() and c["excluded"] == d["excluded"] == e["excluded"],
              "unbalanced admission")
        for r in (b, c, d, e):
            for (prompt, output), (other, reply) in zip(a["model_chat"], r["model_chat"], strict=True):
                check(prompt == other, "changed user prompt")
                changed_answer += reply != output
        one = {q["keys"][0]: q for q in a["parts"]["group"]}
        for q in c["parts"]["group"]:
            base = one[q["keys"][0]]
            check((q["input_sha256"], q["schema_sha256"]) == (base["input_sha256"], base["schema_sha256"]),
                  "different single-item contract")
            matched += 1
            flips += q["text"] != base["text"]
    return dict(shared_single_prompts=matched, changed_single_outputs=flips, changed_chat_vs_A=changed_answer)


def report(groups):
    audit = audit_pairs(groups)
    trials = {k: [g[k] for g in groups] for k in ARMS}
    stats = {k: summarize(v) for k, v in trials.items()}
    for k, items in trials.items():
        row = stats[k]
        counts = sum((x["counts"] for x in items), Counter())
        check(all(row["group"][tag] == counts[tag] for tag in ("tp", "fn", "fp"))
              and all(row["total"][f] == sum(x["bill"][f] for x in items) for f in row["total"]),
              "count or billing mismatch")
        row["relative_to_A"] = contrast(row, stats["A"])
        row["user"]["first"] = distribution([v for x in items for v in x["first"]])
    differences = {}
    for key in PAIRS:
        left, right = (trials[k] for k in key)
        change = changes(left, right)
        if key.startswith("E"):
            check(not change["gained"] and not change["added_false"], "review introduced ineligible messages")
            if change["lost"]:
                change["equal_loss_fp_per_miss"] = round(change["removed_false"]/change["lost"], 5)
        differences[key] = dict(total=change, by_scene=[
            changes(left[i:i+2], right[i:i+2]) for i in range(0, len(left), 2)])
    return dict(methods=stats, changes=differences, audit=audit)


def verified_trials(path, root, protocol, limits, plan):
    rows, sha = read(path)
    head, end = rows[0], rows[-1]
    verify_host(head["host"], 1, "llama3.1:8b")
    mode = head["mode"]
    check(mode in limits and head["protocol"] == protocol, "unknown scope")
    sources = prepare(mode, root)
    jobs = list(plan(sources))
    check([r["kind"] for r in rows] == ["host", "warmup"]+["sample", "trial"]*len(jobs)+["complete"],
          "incomplete experiment")
    check(head["inputs"] == {k: SOURCE[k][1] for k in sources} and head["schema"] and head["temperature"] == 0
          and head["max_tokens"] == 256 and end["runner_parallel"] == [1] and not end["warnings"], "conditions")
    bill = cost([a for r in rows for a in r.get("attempts", [])])
    check(not bill["failed"] and not bill["missing"] and bill["calls"] == end["calls"] <= limits[mode]
          and len(rows[1]["attempts"]) == 1 and rows[1]["attempts"][0]["finish_reason"] == "stop",
          "unaccounted requests")
    truth = laws(root, sources)
    verified = {d: [{} for _ in truth[d]] for d in sources}
    samples = rows[2:-1:2]
    for (d, i, arm, role, events, key), resource, row in zip(jobs, samples, rows[3:-1:2], strict=True):
        factor, repeat = key if isinstance(key, tuple) else (key, None)
        check(all((r["dataset"], r["case"], r["arm"], r["factor"], r.get("repeat")) == (d, i, arm, factor, repeat)
                  for r in (resource, row)), "case order")
        check(resource["valid"] and resource["runner_parallel"] == [1]
              and resource["resident"] == samples[0]["resident"]
              and resource["resident"]["size"] == resource["resident"]["size_vram"] > 0, "residency")
        check(key not in verified[d][i], "duplicate trial")
        verified[d][i][key] = (row, events, inspect(row, events, role, truth[d][i]))
    warmup = cost(rows[1]["attempts"])
    summary = dict(sha256=sha, mode=mode, total=bill, warmup=warmup, inputs=head["inputs"],
                   model=head["host"]["sha256"], elapsed=end["elapsed"],
                   max_temp=max(s["sample"]["temp_c"] for s in samples),
                   min_ram=min(s["sample"]["available_mib"] for s in samples))
    return summary, verified


def reconcile(summary):
    for field, value in summary["total"].items():
        check(value == summary["warmup"][field] + sum(m["total"][field] for d in summary["datasets"].values()
                                                      for m in d["methods"].values()), "unattributed cost")


def replay(path, root=ROOT):
    summary, verified = verified_trials(path, root, "factors", LIMITS, schedule)
    results = {d: [{k: v[2] for k, v in case.items()} for case in cases] for d, cases in verified.items()}
    summary["datasets"] = {name: report(data) for name, data in results.items()}
    reconcile(summary)
    return summary, results


def analyze(path, root=ROOT):
    return replay(path, root)[0]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    p.add_argument("--sensitivity", action="store_true", help="separate post-hoc decision and loss analysis")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--check", type=Path)
    group.add_argument("--out", type=Path)
    args = p.parse_args()
    result, groups = replay(args.source)
    if args.sensitivity:
        from .factor_cost import diagnose
        result = diagnose(result, groups)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True)
            f.write("\n")
    if args.check:
        check(result == json.loads(args.check.read_bytes()), "different factor summary")
    if args.sensitivity:
        print(json.dumps(result, indent=2))
        raise SystemExit(0)
    print(result["total"])
    print("set mode calls tokens tp fp fn timely both fresh wait95 chat95 saving vs A")
    for name, data in result["datasets"].items():
        for method, row in data["methods"].items():
            print(name, method, row["total"]["calls"], row["total"]["known"],
                  *(row["group"][k] for k in ("tp", "fp", "fn", "in_time", "both")),
                  row["timing"]["fresh_in_time"], row["user"]["wait"]["p95"], row["user"]["done"]["p95"],
                  row["relative_to_A"])
        print(data["audit"], "E to D", data["changes"]["ED"]["total"])
