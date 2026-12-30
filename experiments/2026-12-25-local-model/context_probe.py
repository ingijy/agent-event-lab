"""Probe a real local model at the 5,000-message burst boundary.

Refuses to overwrite a previous probe; choose a new --outdir or an empty one.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eventlab.feeds import stream
from eventlab.model import LocalModel
from eventlab.runtime import realtime

try:
    from .run_matrix import warm_model
except ImportError:  # direct path execution: the script directory is on sys.path
    from run_matrix import warm_model


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run the 5,000-message burst probe without overwriting data.")
    ap.add_argument("model")
    ap.add_argument("method", nargs="?", default="batch")
    ap.add_argument("--outdir", type=Path, default=Path(__file__).resolve().parent / "data")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--no-warm", action="store_true")
    args = ap.parse_args(argv)
    target = args.outdir / f"context-{args.model.replace(':', '-')}-{args.method}.json"
    if target.exists():
        raise SystemExit(f"refusing to overwrite existing probe {target}; choose a new --outdir")
    model = LocalModel(args.model, 11434, timeout=args.timeout)
    events = stream("flood", burst=5000, duplicate=0)
    records = []
    if not args.no_warm:
        print("warm:", warm_model(args.model), flush=True)

    def rec(job):
        t0 = time.perf_counter()
        msgs = job.messages()
        row = {"kind": job.kind, "ready": job.ready, "prompt_bytes": job.content_bytes(),
               "messages_bytes": sum(len(m["content"].encode()) for m in msgs),
               "card_count": len(job.cards), "event_count": len(job.events)}
        try:
            reply = model(job)
        except Exception as exc:
            row["error"] = f"{type(exc).__name__}: {exc}"
            records.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
            raise
        row.update(text=reply.text, usage=reply.usage, first_ms=reply.first_ms,
                   wall_ms=round((time.perf_counter() - t0) * 1000, 1))
        records.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        return reply

    started = time.perf_counter()
    try:
        run = realtime(events, rec, method=args.method, slots=1, max_calls=10)
        out = {"status": "ok", "wall_ms": round((time.perf_counter() - started) * 1000, 1),
               "notifications": run["notifications"], "chats": run["chats"],
               "calls": [{k: c.get(k) for k in ("kind", "ready", "start", "end", "bytes", "usage", "items", "cards")} for c in run["calls"]],
               "invalid": run["invalid"]}
    except Exception as exc:
        out = {"status": "error", "error": f"{type(exc).__name__}: {exc}",
               "wall_ms": round((time.perf_counter() - started) * 1000, 1)}
    out["raw"] = records
    args.outdir.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in out.items() if k != "raw"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
