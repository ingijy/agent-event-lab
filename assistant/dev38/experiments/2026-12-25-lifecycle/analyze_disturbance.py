"""Offline disturbance accounting for optional notices and per-item debounce."""
import argparse
import json
import sys
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from eventlab.domain import Event
from eventlab.feeds import SCENES, board, stream
from eventlab.lifecycle import LifecycleLedger
from eventlab.runtime import simulate
from eventlab.scoring import measure, labels

from rule_per_item import simulate_rule_per_item

def summarize_rule_first(events, scene, service=350, slots=1, window=400):
    run = simulate(events, method="rule_first", slots=slots, service=service, window=window)
    return summarize_run(run, scene)


def summarize_run(run, scene):
    m = measure(run, scene)
    optional_key = Counter()
    required_labels, optional_labels = labels()
    for n, verdict in zip(run["notifications"], m["verdicts"]):
        if verdict == "optional":
            optional_key[n["key"]] += 1
    ledger = LifecycleLedger()
    kinds = Counter()
    for n in run["notifications"]:
        rev = ledger.candidate(n["key"], n["text"], n["at"])
        kinds[ledger.deliver(rev.id, n["at"]).kind] += 1
    return {"timely_fresh": m["timely_fresh"], "expected": m["expected"],
            "late": m["late"], "missed": m["missed"], "bad": m["bad"],
            "optional": m["optional"], "requests": m["requests"],
            "optional_by_key": dict(optional_key), "delivery_kinds": dict(kinds),
            "ledger_counts": ledger.counts()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    by_window = defaultdict(dict)
    categories = Counter()
    kinds = Counter()
    optional_kinds = Counter()
    notices = 0
    optional = 0
    for scene in SCENES:
        dups = (0, 50, 90) if scene in ("change", "flood") else (0,)
        for slots, service, window, duplicate in product((1, 2), (150, 350, 900),
                                                         (200, 400, 800), dups):
            run = simulate(stream(scene, duplicate=duplicate), method="rule_first",
                           slots=slots, service=service, window=window)
            m = measure(run, scene)
            notices += len(run["notifications"])
            optional += m["optional"]
            for n, verdict in zip(run["notifications"], m["verdicts"]):
                if verdict == "optional":
                    categories[n["key"]] += 1
            ledger = LifecycleLedger()
            for n, verdict in zip(run["notifications"], m["verdicts"]):
                rev = ledger.candidate(n["key"], n["text"], n["at"])
                delivery = ledger.deliver(rev.id, n["at"])
                kinds[delivery.kind] += 1
                if verdict == "optional":
                    optional_kinds[delivery.kind] += 1
            bucket = by_window[window].setdefault("rule_first", Counter())
            for key in ("timely_fresh", "expected", "late", "missed", "bad", "optional", "requests"):
                bucket[key] += m[key]
            bucket = by_window[window].setdefault("rule_per_item", Counter())
            m2 = measure(simulate_rule_per_item(stream(scene, duplicate=duplicate),
                                                slots=slots, service=service, window=window), scene)
            for key in ("timely_fresh", "expected", "late", "missed", "bad", "optional", "requests"):
                bucket[key] += m2[key]

    events = [board(), Event(370, "inbox", "paper", 1, "@我 请确认清单"),
              Event(425, "control", "prefs", 1, "只提醒地点变更")]
    minimal = simulate(events, method="rule_first", window=800)
    minimal_new = simulate_rule_per_item(events, window=800)
    out = {
        "grid_cells": 288,
        "notice_count": notices, "optional": optional,
        "optional_by_key": dict(categories),
        "notification_delivery_kinds": dict(kinds),
        "optional_delivery_kinds": dict(optional_kinds),
        "by_window": {str(w): {method: dict(vals) for method, vals in methods.items()}
                      for w, methods in by_window.items()},
        "shared_flush_minimal": {
            "rule_first": [[n["at"], n["key"], n["text"]] for n in minimal["notifications"]],
            "rule_per_item": [[n["at"], n["key"], n["text"]] for n in minimal_new["notifications"]],
        },
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if args.out:
        with args.out.open("x", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
            f.write("\n")


if __name__ == "__main__":
    main()
