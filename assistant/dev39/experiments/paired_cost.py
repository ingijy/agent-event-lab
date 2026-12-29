"""Which exact tasks were given up? Only return counts, never identities or text."""
import argparse
import json
from pathlib import Path

from .analyze_roles import check, targets
from .corpus import data, inputs
from .report_roles import read
from .report_transfer import build, LABELS
from .run_transfer import DIGEST, POLICIES, FORMATS, SESSIONS


def changes(truth, before, after):
    a, b = set(before), set(after)
    timely_a, timely_b = [{k for k in truth.intersection(d) if d[k] <= 1500} for d in (before, after)]
    return dict(lost=len((a - b) & truth), gained=len((b - a) & truth),
                new_false=len(b - a - truth), avoided_false=len(a - b - truth),
                timely_to_missed=len(timely_a - b), timely_to_late=len((timely_a & b) - timely_b),
                gained_timely=len(timely_b - timely_a))


def compare(root):
    frozen = build(root)
    source, digest = inputs(root / "inputs.json")
    labels, key = data(root / "truth.json")
    check((digest, key) == (DIGEST, LABELS), "test material changed")
    lookup = [s for stream, pair in zip(source, labels) for s in targets(stream["messages"], pair)]
    truth = {(case, i) for case, need in enumerate(lookup) for i in need}
    out = {}
    for name, _ in SESSIONS:
        rows, sha = read(root / (name + ".jsonl"))
        verified = frozen["sessions"][name]
        check(sha == verified["sha256"], "source changed since audit")
        groups = {}
        for fmt in FORMATS:
            records = [r for r in rows if r["kind"] == "trial" and r["protocol"] == fmt]
            decisions = {m: {} for m in POLICIES}
            for r in records:
                for n in r["alerts"]:
                    index = int(n["key"].removeprefix("group/m-"))
                    decisions[r["policy"]][r["case"], index] = n["at"] - index * 30
            base = verified[fmt]["each"]
            effects = {}
            for m in POLICIES[1:]:
                d = changes(truth, decisions["each"], decisions[m])
                metrics = verified[fmt][m]
                check(base["fn"] + d["lost"] - d["gained"] == metrics["fn"]
                      and base["fp"] + d["new_false"] - d["avoided_false"] == metrics["fp"]
                      and base["timely"] + d["gained_timely"] - d["timely_to_missed"] - d["timely_to_late"]
                      == metrics["timely"], "marginal counts do not balance")
                effects[m] = d
            groups[fmt] = effects
        out[name] = dict(sha256=sha, **groups)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--out", type=Path)
    choice.add_argument("--check", type=Path)
    args = parser.parse_args()
    result = compare(args.root)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, sort_keys=True, indent=2)
            f.write("\n")
    if args.check:
        check(json.loads(args.check.read_text(encoding="utf-8")) == result, "paired comparison changed")
    for process, _ in SESSIONS:
        for protocol in FORMATS:
            for policy, effect in result[process][protocol].items():
                print(process, protocol, policy, *effect.values())
