"""离线复算 5.1 公开工单。仅输出产品用量，不能用来推算 Codex 额度。

来源 ingijy/agent-event-lab@5b2d390990ca94ff67245de9a4e81cbcc08d49b6
evidence/orders/runs.jsonl 与同版 DATA.md。文件字节不完全一致时不标模型。
"""
import hashlib
import json
import re
import sys
from pathlib import Path

SOURCE = "51a717457c544c8241b875201ac921ae9acbb779b1ea4e2e8a72cdbf86dc18f5"
ARMS = ("B0", "B1", "L", "V", "H", "R")
PAIRS = [(s, r) for s in range(6) for r in range(2)]


def unique_keys(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate JSON field")
    return dict(pairs)


def convert(raw: bytes) -> dict:
    verified = hashlib.sha256(raw).hexdigest() == SOURCE
    rows, trials, usage = {}, {}, []
    for line in raw.splitlines():
        row = json.loads(line, object_pairs_hook=unique_keys)
        trial, arm, s, r = (row[k] for k in ("trial", "arm", "scene", "role"))
        if (any(type(n) is not int or n < 0 for n in (trial, s, r))
                or arm not in ARMS or (s, r) not in PAIRS
                or not isinstance(row["calls"], list)):
            raise ValueError("invalid run")
        key = (arm, s, r)
        canonical = json.dumps(row, sort_keys=True, allow_nan=False)
        if trials.setdefault(trial, key) != key or rows.setdefault(key, canonical) != canonical:
            raise ValueError("conflicting run")
    if not rows:
        raise ValueError("empty file")

    totals, arms = {}, {}
    for arm in ARMS:
        stats = {"calls": 0, "input": 0, "output": 0, "missing_usage": 0, "missing_runs": 0}
        arms[arm] = stats
        for s, r in PAIRS:
            if (arm, s, r) not in rows:
                stats["missing_runs"] += 1
                continue
            row = json.loads(rows[arm, s, r])
            amount, missing = 0, not row["calls"]
            for i, call in enumerate(row["calls"]):
                counts = call.get("usage")
                if counts is None:
                    counts = [None, None]
                if (type(counts) is not list or len(counts) != 2 or
                        any(x is not None and (type(x) is not int or x < 0) for x in counts)):
                    raise ValueError("invalid usage")
                if None in counts:
                    missing = True
                    stats["missing_usage"] += 1
                else:
                    amount += sum(counts)
                for field, n in zip(("input", "output"), counts):
                    if n is not None:
                        stats[field] += n
                stats["calls"] += 1
                name = f"orders-5b2d3909:{row['trial']}:{arm}:{s}:{r}:{i}"
                usage.append({"id": hashlib.sha256(name.encode()).hexdigest()[:32],
                              "scope": "product", "model": "Llama 3.1 8B" if verified else None,
                              "effort": None, "input": counts[0], "output": counts[1], "arm": arm})
            if not row["calls"]:
                stats["missing_runs"] += 1
            digest = row.get("input_sha256")
            if not missing and isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest):
                totals[arm, s, r] = (digest, amount)
        # input/output 仅累加已知部分。缺失时不能把小计当成总用量。
        stats["tokens"] = (None if stats["missing_usage"] or stats["missing_runs"]
                           else stats["input"] + stats["output"])

    passed = compared = 0
    for s, r in PAIRS:
        b, candidate = totals.get(("B0", s, r)), totals.get(("R", s, r))
        if b and candidate and b[0] == candidate[0] and b[1] > 0:
            compared += 1
            passed += candidate[1] * 5 <= b[1]
    return {"usage": usage, "summary": {"source_verified": verified, "arms": arms,
            "pairs_80pct": {"passed": passed, "compared": compared, "missing": len(PAIRS) - compared}}}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: orders.py PATH_TO_RUNS")
    try:
        print(json.dumps(convert(Path(sys.argv[1]).read_bytes())))
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
        sys.exit("Cannot import orders: missing, malformed or conflicting records.")
