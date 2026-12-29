"""Summarize real-model JSONL runs without hiding failed or unpriced rows.

Old raw receipts contain ``raw_model_calls.card_count`` even though the older
``run.calls`` rows had no ``cards`` field. The receipt is therefore the source
for empty-candidate counts; if neither source has it the aggregate stays None.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eventlab.scoring import measure, percentile

COUNT_FIELDS = (
    "invalid", "timely", "expected", "late", "missed", "bad", "stale", "optional",
    "timely_fresh", "timely_qualified", "display_changed", "chat_count",
)


def _usage_sum(call):
    usage = call.get("usage")
    if (isinstance(usage, (list, tuple)) and len(usage) == 2
            and all(type(x) is int and x >= 0 for x in usage)):
        return sum(usage)
    return None


def _event_counts(raw_calls, run_calls):
    """Return (event calls, empty-card event calls), or (None, None) if unknown."""
    if isinstance(raw_calls, list):
        if raw_calls and not all("kind" in c and "card_count" in c for c in raw_calls):
            raw_calls = None
        else:
            event = [c for c in raw_calls if c["kind"] == "event"]
            return len(event), sum(c["card_count"] == 0 for c in event)
    if isinstance(run_calls, list):
        if run_calls and not all(isinstance(c.get("cards"), int) for c in run_calls):
            return None, None
        event = [c for c in run_calls if c["kind"] == "event"]
        return len(event), sum(c.get("cards") == 0 for c in event)
    return None, None


def summarize_rows(rows, file="<memory>"):
    by = {}
    for row in rows:
        method = row.get("method")
        if not isinstance(method, str):
            method = "<missing>"
        a = by.setdefault(method, {
            "planned": 0, "rows": 0, "completed": 0, "failed": 0,
            "calls": 0, "missing_usage": 0, "_tokens_sum": 0,
            "event_calls": 0, "empty_event_calls": 0,
            "_tokens_known": True, "_usage_known": True, "_calls_known": True,
            "_event_unknown": 0, **{k: 0 for k in COUNT_FIELDS},
        })
        a["planned"] += 1
        a["rows"] += 1
        raw = row.get("raw_model_calls")
        status = row.get("status")
        if isinstance(raw, list):
            a["calls"] += len(raw)
            a["missing_usage"] += sum(_usage_sum(c) is None for c in raw)
        elif status == "ok":
            calls = row.get("run", {}).get("calls", [])
            a["calls"] += len(calls)
            a["missing_usage"] += sum(_usage_sum(c) is None for c in calls)
        else:
            a["_calls_known"] = False
            a["_usage_known"] = False
        if status != "ok":
            a["failed"] += 1
            a["_tokens_known"] = False
            continue
        a["completed"] += 1
        m = measure(row["run"], row["scene"])
        if isinstance(raw, list):
            vals = [_usage_sum(c) for c in raw]
            row_tokens = sum(vals) if all(v is not None for v in vals) else None
        else:
            row_tokens = m.get("total_tokens")
        if row_tokens is None:
            a["_tokens_known"] = False
        else:
            a["_tokens_sum"] += row_tokens
        for key in COUNT_FIELDS:
            a[key] += m.get(key) or 0
        event, empty = _event_counts(raw, row["run"].get("calls"))
        if event is not None:
            a["event_calls"] += event
            a["empty_event_calls"] += empty
        else:
            a["_event_unknown"] += 1
        for c in row["run"].get("chats", []):
            a.setdefault("first", []).append(c["first"])
            a.setdefault("wait", []).append(c["wait"])
            a.setdefault("done", []).append(c["done"])
    for a in by.values():
        a["quality_complete"] = a["failed"] == 0
        a["cost_complete"] = (a["failed"] == 0 and a["_tokens_known"]
                              and a["_usage_known"] and a["missing_usage"] == 0)
        a["tokens"] = a["_tokens_sum"] if a["cost_complete"] else None
        if not a["_usage_known"]:
            a["missing_usage"] = None
        if not a["_calls_known"]:
            a["calls"] = None
        if a["_event_unknown"]:
            a["event_calls"] = None
            a["empty_event_calls"] = None
        for k in ("first", "wait", "done"):
            vals = [v for v in a.get(k, []) if v is not None]
            a[k + "_p50"] = percentile(vals, .5)
            a[k + "_p95"] = percentile(vals, .95)
            a[k + "_n"] = len(vals)
            a.pop(k, None)
        for k in [k for k in a if k.startswith("_")]:
            a.pop(k)
    return {"file": str(file), "rows": len(rows), "planned": len(rows),
            "completed": sum(a["completed"] for a in by.values()),
            "failed": sum(a["failed"] for a in by.values()), "methods": by}


def summarize(path):
    rows = [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines()]
    return summarize_rows(rows, str(path))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Summarize real-model JSONL runs.")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--out", type=Path, help="write JSON to a new file; existing output is refused")
    args = ap.parse_args()
    out = [summarize(p) for p in args.files]
    text = json.dumps(out, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        with args.out.open("x", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text, end="")
