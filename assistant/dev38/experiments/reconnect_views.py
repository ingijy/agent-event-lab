"""Which *observations* permit a retry without any forbidden twin in this finite set?"""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from .analyze_reconnect import analyze
from .run_reconnect import CONTROL_EDITS, MAIL_EDITS, TIMES, source


def visible(mode, row, split=None):
    """Re-emit exactly the response prefix. No outcome, labels, future packet or arrival count."""
    if mode not in ("snapshot", "generation", "log"):
        raise ValueError("unknown observation")
    first, second = (row["empty"],)*2 if split is None else split
    options = {"history": mode == "log", "generations": mode == "generation"}
    lanes = {"M": iter(source("mail", MAIL_EDITS[row["mail"]], first, **options)),
             "C": iter(source("control", CONTROL_EDITS[row["control"]], second, **options))}
    return tuple((t, next(lanes[lane])) for lane, t in zip(row["order"], TIMES[row["timing"]]) if t <= 300)


def valid(row):
    return row["mail"] in ("stable", "repeat") and row["control"] in ("stable", "repeat")


def paired(rows, mode):
    """Return 1-based line numbers of all needed recoveries and matching forbidden examples."""
    original, wider = {}, {}
    for i, row in enumerate(rows, 1):
        if valid(row) or row["prior"]:
            continue
        original.setdefault(visible(mode, row), i)
        for split in ((False, True), (True, False)):
            wider.setdefault(visible(mode, row, split), (i, split))
    pairs = []
    for i, row in enumerate(rows, 1):
        if not valid(row) or row["prior"]:
            continue
        key = visible(mode, row)
        twin = original.get(key)
        extra = None if twin is not None else wider.get(key)
        pairs.append(dict(needed=i, forbidden=twin, alternative=extra))
    return pairs


def inspect(path):
    with path.open("rb") as f:
        analyze(f)
    rows = [json.loads(b) for b in path.read_bytes().splitlines()]
    result = {}
    for mode in ("snapshot", "generation", "log"):
        groups = defaultdict(Counter)
        pairs = paired(rows, mode)
        for p in pairs:
            kind = ("shared" if p["forbidden"] else "extra" if p["alternative"] else "distinct")
            groups[rows[p["needed"]-1]["timing"]][kind] += 1
        result[mode] = {"counts": dict(groups), "witnesses": pairs}
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("rows", type=Path)
    ap.add_argument("--pairs", action="store_true", help="also show matching line numbers")
    args = ap.parse_args()
    result = inspect(args.rows)
    if not args.pairs:
        result = {k: v["counts"] for k, v in result.items()}
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
