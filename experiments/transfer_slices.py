"""Post-reveal scene diagnostics. Report counts, never names, messages or positions."""
import argparse
from pathlib import Path

from .analyze_roles import check
from .corpus import data
from .report_roles import read
from .report_transfer import build, LABELS
from .run_transfer import FORMATS, POLICIES, SESSIONS


def slices(root):
    report = build(root)
    labels, digest = data(root / "truth.json")
    check(digest == LABELS, "changed labels")
    for name, _ in SESSIONS:
        rows, sha = read(root / (name + ".jsonl"))
        check(sha == report["sessions"][name]["sha256"], "changed raw measurements")
        for fmt in FORMATS:
            for policy in POLICIES:
                result = []
                for group, pair in enumerate(labels):
                    required = {(p, n - 1) for p, task in enumerate(pair) for n in task["need"]}
                    cases = [r for r in rows if r.get("protocol") == fmt and r.get("policy") == policy
                             and r["case"] // 2 == group]
                    sent = {(r["case"] % 2, int(a["key"].removeprefix("group/m-")))
                            for r in cases for a in r["alerts"]}
                    tokens = sum(sum(a["usage"]) for r in cases for a in r["attempts"])
                    result.append((len(sent & required), len(sent - required), len(required - sent), tokens))
                expected = report["sessions"][name][fmt][policy]
                check([sum(x) for x in zip(*result)] == [expected[k] for k in ("tp", "fp", "fn", "known")],
                      "scene breakdown disagrees with total")
                yield name, fmt, policy, result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    print("process protocol policy (TP, FP, FN, tokens) for scenes 1-3")
    for row in slices(args.root):
        print(*row)
