"""Command-line interface. A model connection always requires --model."""
import argparse
import hashlib
import json
import sys
import subprocess
import http.client
from dataclasses import asdict
from pathlib import Path

from .feeds import SCENES, read_events, stream
from .domain import Event
from .model import LocalModel
from .runtime import ALL_METHODS, simulate, realtime
from .scoring import measure, savings


def fingerprint(events):
    b = json.dumps([asdict(e) for e in events], sort_keys=True).encode()
    return hashlib.sha256(b).hexdigest()


def run_one(events, method, slots, args, scene):
    options = dict(method=method, slots=slots, window=args.window, facts=args.facts)
    if args.model:
        runtime = LocalModel(args.model, args.port)
        run = realtime(events, runtime, max_calls=args.max_calls, **options)
    else:
        run = simulate(events, service=args.service, **options)
    return {
        "scene": scene or "custom", "model": args.model, "inputs": len(events),
        "stream_sha256": fingerprint(events), "run": run, "metrics": measure(run, scene),
    }


def parse(argv=None):
    p = argparse.ArgumentParser(description="Event replay. The default is offline simulation.")
    p.add_argument("action", nargs="?", choices=("compare", "run", "gallery", "sweep"),
                   default="compare")
    p.add_argument("--scene", choices=(*SCENES, "all"), default="change")
    p.add_argument("--method", choices=ALL_METHODS, default="hybrid")
    p.add_argument("--slots", choices=(1, 2), type=int, default=1)
    p.add_argument("--window", type=int, default=400, help="batch window in milliseconds")
    p.add_argument("--service", type=int, help="fixed simulated service time in ms (350)")
    p.add_argument("--burst", type=int, default=60)
    p.add_argument("--duplicate", type=int, choices=(0, 50, 90), default=50)
    p.add_argument("--ocr", action="store_true", help="rerun Tesseract on the synthetic screen")
    p.add_argument("--input", type=Path, help="trusted JSONL stream, no scoring")
    p.add_argument("--inject", action="append", default=[], metavar="MS:TEXT",
                   help="insert a user rule or question (turns scoring off)")
    p.add_argument("--model", help="real-time local OpenAI-compatible model name")
    p.add_argument("--port", type=int, default=11434)
    p.add_argument("--max-calls", type=int, default=500, help="per-method loopback call limit")
    p.add_argument("--facts", action="store_true", help="serve explicit state queries without model calls")
    p.add_argument("--out", type=Path, help="new JSON file, or HTML for gallery")
    a = p.parse_args(argv)
    if a.facts and a.action in ("gallery", "sweep"):
        p.error("--facts is available for run and compare")
    if a.scene == "all" and (a.input or a.inject or a.model):
        p.error("use one scene for a custom or live run")
    if a.model and (a.action in ("gallery", "sweep") or a.service is not None):
        p.error("gallery, sweep and --service require simulation")
    if a.action in ("gallery", "sweep") and (a.input or a.inject or a.ocr):
        p.error("gallery and sweep have a fixed set of public fixtures")
    if a.out and a.out.exists():
        p.error(f"{a.out} already exists. Choose a new path.")
    if a.service is None:
        a.service = 350
    return a


def additional(specs, events):
    from .domain import parse_rule, watch_command
    sequence = max((e.seq for e in events if e.source == "control"), default=0)
    for i, spec in enumerate(sorted(specs, key=lambda s: int(s.partition(":")[0])), 1):
        time, _, text = spec.partition(":")
        rule = parse_rule(text) or watch_command(text) is not None
        yield Event(int(time), "control" if rule else "chat",
                    "manual", sequence+i, text)


def report(a):
    scenes = SCENES if a.scene == "all" else (a.scene,)
    results = []
    for scene in scenes:
        events = read_events(a.input) if a.input else stream(
            scene, burst=a.burst, duplicate=a.duplicate, ocr=a.ocr)
        if a.inject:
            events = sorted([*events, *additional(a.inject, events)], key=lambda e: e.at)
        scored = None if a.input or a.inject else scene
        if a.action == "run":
            methods = (a.method,)
        elif a.model:
            methods = ("direct", "batch", "delta", "hybrid", "rule_first")
        else:
            methods = ALL_METHODS
        rows = [run_one(events, m, a.slots, a, scored) for m in methods]
        for row in rows:
            if a.action == "compare":
                row["metrics"]["token_saving"] = savings(row["metrics"], rows[0]["metrics"])
        results.extend(rows)
    return results


def display(rows, detail):
    def value(x):
        return "-" if x is None else str(x)

    print("mode:", rows[0]["run"]["mode"], "| ms | '-' = not measured or not applicable")
    print("timely = label-window match; fresh = timely_fresh (visible text not rewritten); "
          "qual = timely_qualified (expired display)")
    print("chat/digest correctness and user read/handled state are NOT scored by this replay")
    print("scene       method       calls    timely     fresh  qual   late   miss    bad   opt invalid  alert95   chat95    tokens")
    for item in rows:
        m, r = item["metrics"], item["run"]
        if detail:
            for at, tag, text in r["log"]:
                if tag in {"answer", "push", "drop", "digest", "invalid", "control", "skip"}:
                    print(f"{at:6} ms  {tag:8} {text}")
        expected = m.get("expected")
        timely = f"{m['timely']}/{expected}" if expected else "-"
        fresh = (f"{m.get('timely_fresh')}/{expected}" if expected and m.get("timely_fresh") is not None
                 else "-")
        tail = "".join(f"{value(m.get(k)):>6}" for k in ("timely_qualified", "late", "missed", "bad", "optional"))
        print(f"{item['scene']:11} {r['method']:12}{m['requests']:7}{timely:>10}{fresh:>10}{tail}"
              f"{value(m.get('invalid')):>7}{value(m.get('alert_p95')):>9}"
              f"{value(m.get('chat_p95')):>9}{value(m.get('total_tokens')):>10}")
        if m["invalid"]:
            print("Warning: invalid model decisions:", m["invalid"])
        if m["state_reads"]:
            print("       local state reads", m["state_reads"], "| all chat delivery P95 (ms)", m["response_p95"])


def main(argv=None):
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8" and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    a = parse(argv)
    try:
        if a.action == "gallery":
            from .gallery import render
            path = a.out or Path("eventlab.html")
            html = render()
            with path.open("x", encoding="utf-8", newline="") as f:
                f.write(html)
            print(path)
            return
        if a.action == "sweep":
            from .sweep import sweep
            rows = sweep()
            for k, v in rows["summary"].items():
                print(k, json.dumps(v, ensure_ascii=False))
        else:
            rows = report(a)
            display(rows, a.action == "run")
        if a.out:
            with a.out.open("x", encoding="utf-8") as out:
                json.dump(rows, out, ensure_ascii=False, indent=2, allow_nan=False)
                out.write("\n")
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError, http.client.HTTPException) as err:
        raise SystemExit(f"Replay stopped: {err}") from err
