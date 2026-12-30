"""Replay only observations. Decode, count and time every attempt; scoring is a separate process."""
import argparse
import time
from datetime import datetime, timezone
from pathlib import Path

from eventlab.cli import fingerprint
from eventlab.model import LocalModel
from eventlab.runtime import drive
from eventlab.triage import METHODS, PROTOCOLS, ReviewEngine, feed
from .corpus import inputs
from .host import current_model, gpu, session
from .record import Meter, write_line

EXAMPLE = Path(__file__).with_name("example.json")


def order(round_id, case):
    offset = case % len(METHODS)
    cycle = METHODS[offset:] + METHODS[:offset]
    return cycle[::-1] if round_id % 2 else cycle


def trial(texts, role, policy, model, slots, gap=30, protocol="index"):
    events = feed(texts, gap)
    engine = ReviewEngine(policy, role, slots, protocol)
    meter = Meter(model)
    error = None
    try:
        drive(events, meter, engine, max_calls=len(events))
        if engine.unstarted or meter.peak > slots:
            raise RuntimeError("queue accounting did not balance")
    except Exception as exc:
        error = type(exc).__name__
    run = engine.out
    return dict(policy=policy, input_hash=fingerprint(events), error=error,
                invalid=run["invalid"], unstarted_peak=run["unstarted_peak"],
                excluded=run["excluded"], alerts=run["notifications"], chats=run["chats"],
                receipts=run["calls"], **meter.evidence())


def warm(model, stream, protocol):
    engine = ReviewEngine("each", "物流", protocol=protocol)
    engine.arrive(feed(["请物流负责人核对订单。"])[0])
    job = engine.take(0)
    meter = Meter(model)
    try:
        reply = meter(job)
    finally:
        write_line(stream, kind="warmup", **meter.evidence())
    job.select(reply.text)
    if reply.finish_reason != "stop" or not reply.usage:
        raise RuntimeError("warmup missing stop or usage")


def sample(process, device):
    import psutil

    parent = psutil.Process(process.pid)
    processes = [parent] + parent.children(recursive=True)
    rss = sum(p.memory_info().rss for p in processes)
    cpu = [p.cpu_times() for p in processes]
    resources = dict(ollama_rss_mib=round(rss / 2**20, 1),
                     ollama_cpu_s=round(sum(t.user + t.system for t in cpu), 2),
                     available_mib=psutil.virtual_memory().available // 2**20)
    if device == "cuda":
        resources.update(gpu())
    if resources["available_mib"] < 900 or resources.get("temp_c", 0) >= 85:
        raise RuntimeError("resource stop")
    return resources


def run(args, *, plan=None, ceiling=None):
    sources, source_hash = inputs(args.inputs)
    if args.out.exists():
        raise FileExistsError(args.out)
    if args.gap < 1 or args.gap > 2000:
        raise ValueError("gap must be 1..2000 ms")
    with session(args.model, args.slots, device=args.device) as (port, info, proc, warnings):
        model = LocalModel(args.model, port, timeout=60, structured=True)
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            start = time.perf_counter()
            preheat = args.warm_protocol or args.protocol
            write_line(f, kind="host", host=info, input_sha256=source_hash, gap=args.gap, warm_protocol=preheat,
                       utc=datetime.now(timezone.utc).isoformat(), rounds=args.rounds,
                       schema=True, temperature=0, max_tokens=256, protocol=args.protocol,
                       clock=time.get_clock_info("perf_counter").implementation)
            try:
                warm(model, f, preheat)
                write_line(f, kind="resident", resident=current_model(port, info["sha256"], args.device),
                           runner_parallel=info["runner_parallel"])
                calls = 1
                for repeat in range(args.rounds):
                    for index, stream in enumerate(sources):
                        for profile, role in enumerate(stream["profiles"]):
                            case = 2 * index + profile
                            if plan:
                                variants = plan(case)
                            else:
                                variants = [(p, args.protocol) for p in order(repeat, case)]
                                if case == 0:
                                    variants.insert(0, ("idle", args.protocol))
                            for policy, protocol in variants:
                                texts = [] if policy == "idle" else stream["messages"]
                                if ceiling is not None and calls + len(texts) + 2 > ceiling:
                                    raise RuntimeError("insufficient call budget for next trial")
                                result = trial(texts, role, "each" if policy == "idle" else policy,
                                               model, args.slots, args.gap, protocol)
                                result["policy"] = policy
                                if plan:
                                    result["protocol"] = protocol
                                calls += len(result["attempts"])
                                write_line(f, kind="trial", repeat=repeat, case=case, **result)
                                if warnings or result["error"]:
                                    raise RuntimeError(f"trial interrupted: {result['error'] or warnings[0]}")
                                if plan and (result["invalid"] or any(not a["usage"] or a["finish_reason"] != "stop"
                                                                     for a in result["attempts"])):
                                    raise RuntimeError("invalid or unmetered result")
                            snapshot = sample(proc, args.device)
                            write_line(f, kind="checkpoint", repeat=repeat, case=case, sample=snapshot,
                                       resident=current_model(port, info["sha256"], args.device),
                                       elapsed_s=round(time.perf_counter() - start, 2))
                            print("round", repeat + 1, "case", case + 1, "calls", calls,
                                  "remaining RAM (MiB)", snapshot["available_mib"], flush=True)
                write_line(f, kind="complete", calls=calls, warnings=warnings, runner_parallel=info["runner_parallel"],
                           elapsed_s=round(time.perf_counter() - start, 2))
            except Exception as exc:
                write_line(f, kind="abort", error=type(exc).__name__, warnings=warnings)
                raise


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--inputs", type=Path, default=EXAMPLE)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--model", default="llama3.2:latest")
    p.add_argument("--slots", type=int, choices=(1, 2), default=1)
    p.add_argument("--rounds", type=int, choices=(1, 2), default=1)
    p.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    p.add_argument("--gap", type=int, default=30)
    p.add_argument("--protocol", choices=PROTOCOLS, default="index")
    p.add_argument("--warm-protocol", choices=PROTOCOLS, help="isolate the first warmup prompt")
    run(p.parse_args())
