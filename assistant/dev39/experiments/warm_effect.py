"""Pair the first rounds, including prompts that could not be matched across schedules."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from eventlab.triage import METHODS
from .analyze_roles import analyze, check, section, targets
from .corpus import data, inputs
from .record import cost
from .report_roles import ANSWERS, OBSERVATIONS, read, verify_host


def match(a, b):
    """Group by case, message keys, prompt, response format and call kind before comparing answers."""
    def gather(rows):
        groups = defaultdict(Counter)
        for row in rows:
            for q in row["attempts"]:
                key = (q["kind"], row["case"], tuple(q["keys"]), q["input_sha256"], q.get("schema_sha256"))
                groups[key][(q["text"], q["finish_reason"])] += 1
        return groups

    before, after = gather(a), gather(b)
    counts = {kind: dict(identical=0, changed=0, before_only=0, after_only=0) for kind in ("chat", "event")}
    for key in before.keys() | after.keys():
        old, new = before[key], after[key]
        paired = min(old.total(), new.total())
        equal = (old & new).total()
        v = counts[key[0]]
        v["identical"] += equal
        v["changed"] += paired - equal
        v["before_only"] += old.total() - paired
        v["after_only"] += new.total() - paired
    return counts


def build(root):
    obs, truth = root / "inputs.json", root / "truth.json"
    streams, digest = inputs(obs)
    labels, key = data(truth)
    check(digest == OBSERVATIONS and key == ANSWERS, "incorrect transfer set")
    lookup = [s for stream, pair in zip(streams, labels) for s in targets(stream["messages"], pair)]
    runs, report = {}, {}
    for protocol, other in (("index", "vote"), ("vote", "index")):
        for cross in (False, True):
            p = root / (f"warm-{protocol}.jsonl" if cross else f"runs-d3574fd/8b-s1-{protocol}.jsonl")
            v = analyze(p, obs, truth)
            rows, sha = read(p)
            verify_host(v["host"], 1, "llama3.1:8b")
            check(v["gap"] == 30 and v["protocol"] == protocol and v["rounds"] == (1 if cross else 2)
                  and rows[-1]["runner_parallel"] == [1] and rows[0].get("warm_protocol", protocol)
                  == (other if cross else protocol), "wrong parameters")
            runs[protocol, cross] = (rows, sha)
    for protocol, other in (("index", "vote"), ("vote", "index")):
        raw, old = runs[protocol, False]
        replica, new = runs[protocol, True]
        check(raw[0]["host"]["sha256"] == replica[0]["host"]["sha256"]
              and raw[0]["host"]["version"] == replica[0]["host"]["version"], "backend change")
        for field in ["input_sha256", "schema_sha256"]:
            check(replica[1]["attempts"][0][field] == runs[other, False][0][1]["attempts"][0][field],
                  "not the opposite warmup")
        trials = [[t for t in records if t["kind"] == "trial" and t["repeat"] == 0]
                  for records in (raw, replica)]
        order_a, order_b = [[(t["case"], t["policy"]) for t in ts] for ts in trials]
        check(order_a == order_b, "changed schedule")
        out = {}
        for method in (*METHODS, "idle"):
            groups = [[t for t in ts if t["policy"] == method] for ts in trials]
            seen = [{(t["case"], n["key"]) for t in g for n in t["alerts"]} for g in groups]
            out[method] = dict(**match(*groups), flips=len(seen[0] ^ seen[1]))
            for key, g in zip(("original", "crossed"), groups):
                v = section(g, streams, lookup, 1, 30)
                out[method][key] = {k: v[k] for k in
                                    ("known", "tp", "fp", "fn", "timely", "invalid", "valid_for_ratio")}
        report[protocol] = dict(original_sha256=old, crossed_sha256=new, policies=out,
                                extra=cost([a for t in replica for a in t.get("attempts", [])]))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = build(args.root)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, sort_keys=True, indent=2, allow_nan=False)
            f.write("\n")
    for name, group in result.items():
        print(name, group["extra"])
        for m, row in group["policies"].items():
            print(m, "events", row["event"], "chats", row["chat"], "delivered flips", row["flips"])
