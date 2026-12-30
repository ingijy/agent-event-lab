"""Offline replication of selected claims. No model, input capture or report writes."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from . import (analyze_chunks, analyze_continuous, analyze_factors, analyze_guard, analyze_joint, analyze_live, analyze_mixed,
               analyze_reserve, analyze_restart, analyze_roles, analyze_split, analyze_yield, check_keys,
               observe_receipts, paired_cost, report_roles, report_transfer, rotation,
               single_choice, warm_effect)

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence"


def match(label, actual, filename):
    saved = json.loads((EVIDENCE / filename).read_bytes())
    if actual != saved:
        raise ValueError(f"{label} disagrees with the saved summary {filename}")
    bill = actual.get("total", {})
    suffix = f"  {bill['calls']} attempts, {bill['known']} known tokens" if "known" in bill else ""
    print(f"matched  {label}{suffix}", flush=True)


def historical():
    # The original analyzers also work as standalone commands, and alter sys.path.
    def read_cli(name):
        raw = subprocess.check_output([sys.executable, "-B", "-S", "-X", "utf8", "-m",
                                       "experiments." + name], cwd=ROOT)
        return json.loads(raw)

    matrix = read_cli("2026-12-25-local-model.reconcile")
    print("matched  05 matrix,", matrix["rows"], "rows,", matrix["raw_calls"], "calls")
    folder = "2026-12-25-lifecycle"
    for module, file in (("analyze_wait", "summary.json"), ("analyze_disturbance", "disturbance.json")):
        match(module, read_cli(folder + "." + module), ROOT / "experiments" / folder / file)


def comparisons(development):
    label = "dev" if development else "public"
    directory = ROOT.parent / "mixed-check" if development else EVIDENCE
    for name, analyze in (("mixed", analyze_mixed.analyze), ("codec", analyze_mixed.analyze),
                          ("reserve", analyze_reserve.analyze), ("split", analyze_split.analyze),
                          ("factors", analyze_factors.analyze), ("chunks", analyze_chunks.analyze)):
        filename = (("dev" if name == "mixed" else name) if development else name + "-public")
        kwargs = dict(codec=True) if name == "codec" else {}
        source = directory / (filename + "-8b.jsonl")
        with source.open("rb") as trace:
            header = json.loads(trace.readline())
        if header.get("kind") != "host" or header.get("mode") != ("development" if development else "example"):
            raise ValueError("unexpected dataset scope for " + filename)
        if name == "factors":
            from .deadline import compute
            from .factor_cost import diagnose
            report, groups = analyze_factors.replay(source, ROOT)
            match(name + " " + label + " sensitivity", diagnose(report, groups), name + "-" + label + "-diagnosis.json")
            match("deadlines " + label, compute(source, report, groups), "deadline-" + label + ".json")
        else:
            report = analyze(source, ROOT, **kwargs)
        match(name + " " + label, report, name + "-" + label + "-summary.json")


def public():
    historical()
    match("restart", analyze_restart.analyze(EVIDENCE / "restart.jsonl"), "restart-summary.json")
    for size in ("3b", "8b"):
        for tag in ("1", "vote"):
            analyze_roles.analyze(EVIDENCE / f"public-{size}-{tag}.jsonl",
                                  ROOT / "experiments/example.json", ROOT / "experiments/example-answers.json")
        rotation.summarize(EVIDENCE / f"rotation-{size}.jsonl")
        check_keys.analyze(EVIDENCE / f"keys-{size}.jsonl")
    observe_receipts.observe()
    print("replayed role examples, receipt history, position and key controls for 3B and 8B")
    for name, analyzer in (("joint", analyze_joint.summarize), ("live", analyze_live.analyze),
                           ("guard", analyze_guard.analyze), ("single-choice", single_choice.analyze),
                           ("continuous-short", analyze_continuous.analyze),
                           ("continuous", analyze_continuous.analyze)):
        match(name, analyzer(EVIDENCE / f"{name}-8b.jsonl"), f"{name}-summary.json")
    comparisons(False)
    result = analyze_yield.analyze(EVIDENCE / "yield-8b.jsonl")
    total = result["total"]
    if not total["missing"] or total["total"] is not None:
        raise ValueError("withdrawn requests lost their unknown usage")
    print("replayed yield,", total["calls"], "attempts,", total["known"], "known tokens,",
          total["missing"], "missing bills. Exact total UNKNOWN.")


def local():
    roles, transfer = ROOT.parent / "role-check", ROOT.parent / "transfer-2"
    if not all(d.is_dir() for d in (roles, transfer, ROOT.parent / "mixed-check")):
        raise FileNotFoundError("--local requires all three unpublished sibling directories")
    match("06 roles", report_roles.build(roles), "role-summary.json")
    match("06 warmup", warm_effect.build(roles), "warm-effect.json")
    match("10 roles", report_transfer.build(transfer), "transfer-summary.json")
    match("10 pairs", paired_cost.compare(transfer), "transfer-pairs.json")
    comparisons(True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true", help="also check unpublished sibling directories")
    parser.add_argument("--enumerate", action="store_true", help="also run the full list traversal experiment")
    flags = parser.parse_args()
    public()
    if flags.enumerate:
        from .paging import compare
        match("paging", compare(), "paging.json")
    if flags.local:
        local()
    else:
        print("unpublished development sets NOT checked")
    print("selected checks completed, no model invoked")
