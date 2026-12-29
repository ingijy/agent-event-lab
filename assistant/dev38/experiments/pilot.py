"""Small protocol probe. Run from the checkout root with python -B -m experiments.pilot."""
import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from eventlab.cli import fingerprint
from eventlab.feeds import stream
from eventlab.model import LocalModel
from eventlab.runtime import realtime
from eventlab.scoring import measure
from .host import current_model, gpu, session


def pilot(out, name, device="cuda"):
    trials = [("two", "hybrid"), ("two", "direct"), ("dense", "batch"),
              ("flood", "hybrid"), ("flood", "batch"), ("flood", "direct"),
              ("change", "hybrid"), ("recovery", "direct")]
    if out.exists():
        raise FileExistsError(out)
    with session(name, device=device) as (port, info, process, warnings):
        def emit(**entry):
            f.write(json.dumps(entry, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")
            f.flush()

        with out.open("x", encoding="utf-8", newline="\n") as f:
            emit(host=info, utc=datetime.now(timezone.utc).isoformat(), burst=8, duplicate=0,
                 trials=trials, temperature=0, max_tokens=256, max_calls=16, warmup=False)
            model = LocalModel(name, port)
            for scene, method in trials:
                calls = []

                def observe(job):
                    start = time.monotonic_ns()
                    row = dict(kind=job.kind, cards=len(job.cards), context=job.context)
                    calls.append(row)
                    try:
                        reply = model(job)
                        row.update(reply=reply.text, usage=reply.usage, first_ms=reply.first_ms)
                        return reply
                    except Exception as exc:
                        row["failure"] = type(exc).__name__
                        raise
                    finally:
                        row["elapsed_ms"] = round((time.monotonic_ns() - start) / 1e6, 2)

                events = stream(scene, burst=8, duplicate=0)
                entry = dict(scene=scene, method=method, stream_sha256=fingerprint(events), calls=calls)
                try:
                    run = realtime(events, observe, method=method, max_calls=16)
                    entry.update(metrics=measure(run, scene), notices=run["notifications"],
                                 chats=run["chats"], digests=run["digests"],
                                 resident=current_model(port, info["sha256"], device), warnings=list(warnings))
                except Exception as exc:
                    emit(**entry, error=type(exc).__name__)
                    raise
                emit(**entry)
                m = entry["metrics"]
                print(scene, method, m["requests"], "invalid", m["invalid"], "tokens", m["total_tokens"],
                      "on time", m["timely"], "missed", m["missed"], flush=True)
                if warnings or process.poll() is not None:
                    raise RuntimeError("truncation or service exit")
            emit(complete=True, after=gpu() if device == "cuda" else {})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--model", default="llama3.2:latest")
    parser.add_argument("--device", default="cuda", choices=("cpu", "cuda"))
    args = parser.parse_args()
