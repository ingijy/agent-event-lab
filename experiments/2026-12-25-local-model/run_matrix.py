"""Run the public synthetic scenarios against one warmed local model.

This is a measurement harness, not a change to eventlab's scheduling semantics.
Raw model replies are kept even when they are invalid. Provider exceptions abort
that one (scene, method) cell and are retained as an error row; no score is
invented for it.
"""
import argparse
import datetime as dt
import hashlib
import http.client
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eventlab.cli import fingerprint
from eventlab.feeds import SCENES, stream
from eventlab.model import LocalModel
from eventlab.runtime import ALL_METHODS, realtime
from eventlab.scoring import measure

METHODS = ("direct", "batch", "delta", "hybrid")


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def warm_model(name, port=11434, timeout=180):
    """Load weights once outside every measurement row; keep the server model resident."""
    body = json.dumps({"model": name, "prompt": "Reply with OK", "stream": False,
                       "keep_alive": "30m", "options": {"num_predict": 4}}).encode()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        t0 = time.perf_counter()
        conn.request("POST", "/api/generate", body, {"Content-Type": "application/json"})
        response = conn.getresponse()
        data = response.read()
        if response.status != 200:
            raise RuntimeError(f"warmup HTTP {response.status}: {data[:200]!r}")
        parsed = json.loads(data)
        return {"load_duration_ns": parsed.get("load_duration"),
                "warm_wall_ms": round((time.perf_counter() - t0) * 1000, 1)}
    finally:
        conn.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--scenes", default="all")
    ap.add_argument("--methods", default=",".join(METHODS),
                    help="comma-separated methods; defaults to the four legacy controls; "
                         "use direct,batch,delta,hybrid,rule_first for all five")
    ap.add_argument("--slots", type=int, default=1)
    ap.add_argument("--window", type=int, default=400)
    ap.add_argument("--timeout", type=int, default=90)
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--order-seed", type=int, default=0)
    ap.add_argument("--outdir", default="local/real-matrix")
    ap.add_argument("--no-warm", action="store_true")
    args = ap.parse_args()
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    out = outdir / f"matrix-{args.tag}.jsonl"
    if out.exists():
        raise SystemExit(f"refusing to overwrite {out}")
    if not args.no_warm:
        print("warm:", args.model, warm_model(args.model), flush=True)
    scenes = SCENES if args.scenes == "all" else tuple(args.scenes.split(","))
    methods = tuple(args.methods.split(","))
    unknown = [m for m in methods if m not in ALL_METHODS]
    if unknown:
        raise SystemExit(f"unknown methods: {unknown}")
    model = LocalModel(args.model, 11434, timeout=args.timeout)
    lock = threading.Lock()
    total_raw = 0

    def one(scene, method, repeat, order_index):
        nonlocal total_raw
        events = stream(scene)
        raw = []
        base = {"model": args.model, "scene": scene, "method": method, "repeat": repeat,
                "order_index": order_index, "slots": args.slots, "window": args.window,
                "inputs": len(events), "stream_sha256": fingerprint(events), "started_at": utc_now()}

        def recording(job):
            nonlocal total_raw
            t0 = time.perf_counter_ns()
            messages = job.messages()
            prompt = json.dumps(messages, ensure_ascii=False, separators=(",", ":"))
            row = {"kind": job.kind, "ready": job.ready, "card_count": len(job.cards),
                   "event_count": len(job.events), "cards": [c.text for c in job.cards],
                   "prompt_bytes": job.content_bytes(),
                   "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
                   "messages": messages}
            try:
                reply = model(job)
            except Exception as exc:
                row.update(error=f"{type(exc).__name__}: {exc}", elapsed_ms=round((time.perf_counter_ns()-t0)/1e6, 1))
                raw.append(row)
                total_raw += 1
                raise
            row.update(text=reply.text, first_ms=reply.first_ms, usage=reply.usage,
                       elapsed_ms=round((time.perf_counter_ns()-t0)/1e6, 1))
            raw.append(row)
            total_raw += 1
            return reply

        t0 = time.perf_counter()
        try:
            run = realtime(events, recording, method=method, slots=args.slots,
                           window=args.window, max_calls=500)
            m = measure(run, scene)
            row = {**base, "status": "ok", "wall_ms": round((time.perf_counter()-t0)*1000, 1),
                   "metrics": m, "run": run, "raw_model_calls": raw}
        except Exception as exc:
            row = {**base, "status": "error", "wall_ms": round((time.perf_counter()-t0)*1000, 1),
                   "error": f"{type(exc).__name__}: {exc}", "raw_model_calls": raw}
        with open(out, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        status = row["status"]
        if status == "ok":
            print(f"{args.tag} r{repeat} {scene:9} {method:6} calls={m['requests']:3} tokens={m['total_tokens']} "
                  f"invalid={m['invalid']:3} timely={m['timely']}/{m['expected']} late={m['late']} miss={m['missed']} bad={m['bad']} "
                  f"p95={m['alert_p95']} wall={row['wall_ms']}ms", flush=True)
        else:
            print(f"{args.tag} r{repeat} {scene:9} {method:6} ERROR {row['error']} raw={len(raw)}", flush=True)

    order_index = 0
    for repeat in range(args.repeats):
        scene_order = list(scenes)
        # Rotate start point by repeat; keep the source scenario order within a repeat.
        shift = repeat % len(scene_order)
        scene_order = scene_order[shift:] + scene_order[:shift]
        for si, scene in enumerate(scene_order):
            method_order = list(methods)
            shift = (repeat + si + args.order_seed) % len(method_order)
            method_order = method_order[shift:] + method_order[:shift]
            for method in method_order:
                one(scene, method, repeat, order_index)
                order_index += 1
    print(f"DONE {out} rows raw_model_calls={total_raw}", flush=True)


if __name__ == "__main__":
    main()
