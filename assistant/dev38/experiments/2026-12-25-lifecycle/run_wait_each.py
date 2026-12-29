"""Run the wait_each contrast on a warmed local model; never overwrites output."""
import argparse
import datetime as dt
import hashlib
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PREV = HERE.parent / "2026-12-25-local-model"
for path in (ROOT, PREV, HERE):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from eventlab.cli import fingerprint
from eventlab.feeds import SCENES, stream
from eventlab.model import LocalModel
from eventlab.scoring import measure
from run_matrix import warm_model
from wait_each import realtime_wait_each


def main():
    ap = argparse.ArgumentParser(description="Real-model wait_then_review_each experiment (explicit, not a default).")
    ap.add_argument("model", nargs="?", default="llama3.1:8b")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--outdir", type=Path, default=HERE / "data")
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--timeout", type=int, default=90)
    ap.add_argument("--no-warm", action="store_true")
    args = ap.parse_args()
    out = args.outdir / f"wait-each-{args.tag}.jsonl"
    if out.exists():
        raise SystemExit(f"refusing to overwrite existing output {out}")
    args.outdir.mkdir(parents=True, exist_ok=True)
    local = LocalModel(args.model, 11434, timeout=args.timeout)
    if not args.no_warm:
        print("warm:", args.model, warm_model(args.model), flush=True)
    total_calls = 0
    for repeat in range(args.repeats):
        scenes = list(SCENES)
        scenes = scenes[repeat % len(scenes):] + scenes[:repeat % len(scenes)]
        for scene in scenes:
            events = stream(scene)
            raw = []

            def record(job):
                nonlocal total_calls
                t0 = time.perf_counter_ns()
                messages = job.messages()
                prompt = json.dumps(messages, ensure_ascii=False, separators=(",", ":"))
                row = {"kind": job.kind, "ready": job.ready, "card_count": len(job.cards),
                       "event_count": len(job.events), "cards": [c.text for c in job.cards],
                       "prompt_bytes": job.content_bytes(),
                       "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
                       "messages": messages}
                try:
                    reply = local(job)
                except Exception as exc:
                    row.update(error=f"{type(exc).__name__}: {exc}",
                               elapsed_ms=round((time.perf_counter_ns() - t0) / 1e6, 1))
                    raw.append(row)
                    total_calls += 1
                    raise
                row.update(text=reply.text, first_ms=reply.first_ms, usage=reply.usage,
                           elapsed_ms=round((time.perf_counter_ns() - t0) / 1e6, 1))
                raw.append(row)
                total_calls += 1
                return reply

            started = time.perf_counter()
            try:
                run = realtime_wait_each(events, record, slots=1, window=400, max_calls=500)
                row = {"model": args.model, "tag": args.tag, "repeat": repeat, "scene": scene,
                       "method": run["method"], "status": "ok", "inputs": len(events),
                       "stream_sha256": fingerprint(events), "started_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                       "wall_ms": round((time.perf_counter() - started) * 1000, 1),
                       "metrics": measure(run, scene), "run": run, "raw_model_calls": raw}
            except Exception as exc:
                row = {"model": args.model, "tag": args.tag, "repeat": repeat, "scene": scene,
                       "method": "wait_each", "status": "error", "inputs": len(events),
                       "stream_sha256": fingerprint(events), "error": f"{type(exc).__name__}: {exc}",
                       "raw_model_calls": raw}
            with out.open("a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            if row["status"] == "ok":
                m = row["metrics"]
                print(f"wait_each r{repeat} {scene:9} calls={m['requests']:2} tokens={m['total_tokens']} "
                      f"invalid={m['invalid']} timely={m['timely']}/{m['expected']} "
                      f"fresh={m['timely_fresh']} late={m['late']} miss={m['missed']} wall={row['wall_ms']}ms",
                      flush=True)
            else:
                print(f"wait_each r{repeat} {scene:9} ERROR {row['error']} raw={len(raw)}", flush=True)
    print(f"DONE {out} rows={args.repeats * len(SCENES)} raw_model_calls={total_calls}", flush=True)


if __name__ == "__main__":
    main()
