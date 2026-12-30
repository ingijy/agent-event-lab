"""One warmed, loopback-only process. No labels are used to run the twelve public scenes."""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
from importlib import import_module
from math import isfinite
from pathlib import Path
import time

from eventlab.cli import fingerprint
from eventlab.feeds import SCENES, stream
from eventlab.model import LocalModel, Reply
from eventlab.runtime import Engine, drive
from .host import current_model, session
from .record import Meter, recorded_job, write_line, fingerprint as prompt_hash
from .run_roles import sample, warm

METHODS = ("direct", "delta", "wait_each", "hybrid", "rule_first", "rule_per_item")
SPECIALS = {"wait_each": import_module("experiments.2026-12-25-lifecycle.wait_each").WaitEachEngine,
            "rule_per_item": import_module("experiments.2026-12-25-lifecycle.rule_per_item").RulePerItemEngine}
BUDGET = 700


def order(i, repeat):
    offset = i % len(METHODS)
    seq = METHODS[offset:] + METHODS[:offset]
    return seq[::-1] if repeat else seq


def create(method):
    return SPECIALS[method]() if method in SPECIALS else Engine(method)


class ClockTrace:
    """Delegate the complete single-slot runtime while keeping only dispatch boundaries."""

    def __init__(self, engine):
        self.inner = engine
        self.timeline = []

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def flush(self, at):
        self.timeline.append(["flush", at])
        self.inner.flush(at)

    def take(self, at):
        self.timeline.append(["take", at])
        return self.inner.take(at)

    def finish(self, job, start, end, reply):
        self.timeline.append(["finish", end])
        self.inner.finish(job, start, end, reply)


def outputs(engine):
    return {k: v for k, v in engine.out.items() if k != "log"} | {"mode": "realtime"}


def clock_bounds(calls, attempts, elapsed):
    """Bound dispatch origin minus Meter origin. Pass attempts in publication order.

    Both clocks use perf_counter_ns. Dispatch floors to ms, Meter rounds to
    0.001 ms. The worker starts before the measured request, publication follows
    its end. One offset must work for every pair, including parallel calls.
    """
    def valid_ms(n):
        return type(n) in (int, float) and isfinite(n) and n >= 0

    if not valid_ms(elapsed):
        raise ValueError("missing trial duration")
    lower, upper = -float("inf"), float("inf")
    for c, a in zip(calls, attempts, strict=True):
        start, end = c["start"], c["end"]
        left, right, first = a["start_ms"], a["end_ms"], a["first_ms"]
        if (type(start) is not int or type(end) is not int or not 0 <= start <= end
                or not valid_ms(left) or not valid_ms(right) or not left <= right <= elapsed
                or type(first) is not int or not 0 <= first <= right - left + 1):
            raise ValueError("invalid worker, request or first-token interval")
        lower = max(lower, right - end - 1.001)
        upper = min(upper, left - start + .001)
        if lower > upper:
            raise ValueError("no shared origin can place every request inside its worker interval")
    return lower, upper


def single_read_entries(timeline):
    """Only per-answer traces have one read boundary per state reply."""
    reads = [op for op in timeline if op and op[0] == "read_one"]
    if reads and any(op and op[0] == "read" for op in timeline):
        raise ValueError("mixed read and read_one operations in one trial")
    return reads


def recover(row, events, *, observer=None, admit=None):
    """Check dispatch, responses and deliveries, including out-of-order ticketed completions."""
    def require(ok):
        if not ok:
            raise ValueError("clock, prompt or delivery mismatch")

    engine = create(row["run"]["method"]) if observer is None else observer
    parallel = admit is not None
    require(not row["error"] and row["stream_sha256"] == fingerprint(events)
            and engine.slots == (2 if parallel else 1))
    calls, attempts = row["run"]["calls"], row["attempts"]
    require(len(calls) == len(attempts) and row["timeline"])
    single_read_entries(row["timeline"])  # Check before the observer receives any output.
    require(len({a.get("key_format", "source") for a in attempts}) <= 1)
    if parallel:
        require(all(type(a.get("ticket")) is int for a in attempts))
        require(sorted(a["ticket"] for a in attempts) == list(range(len(attempts))))
        attempts = sorted(attempts, key=lambda a: a["ticket"])
    i = j = submitted = 0
    last, active = -1, {}
    frontier = 0
    published = []
    for action in row["timeline"]:
        operation, at, *extra = action
        require(type(at) is int and at >= last)
        if operation == "flush":
            # A newly posted message may share a millisecond with an earlier
            # flush. Online traces record the exact ingested prefix length.
            if observer is None:
                require(not extra)
                limit = len(events)
            else:
                require(len(extra) == 1 and type(extra[0]) is int and i <= extra[0] <= len(events))
                limit = extra[0]
            while i < limit and events[i].at <= at:
                engine.arrive(events[i])
                i += 1
            if observer is not None:
                require(i == limit and i >= frontier and (i == len(events) or events[i].at >= at))
            engine.flush(at)
        elif operation == "read_one":
            # New traces separate receiver writes, even within one millisecond.
            # Distinguish consumed input from already accepted but queued input.
            require(observer is not None and len(extra) == 3 and all(type(x) is int for x in extra))
            end, consumed, admitted = extra
            require(at <= end and i <= consumed <= admitted <= len(events) and admitted >= frontier)
            while i < consumed:
                require(events[i].at <= at)
                engine.arrive(events[i])
                i += 1
            require(engine.reads and (admitted == len(events) or events[admitted].at >= end))
            require(engine.state.expiry is None or engine.state.expiry > end)
            require(engine.state.fresh_sample(at) == engine.state.fresh_sample(end))
            rest = engine.reads[1:]
            del engine.reads[1:]
            answer, = engine.prepare_reads(at)
            if consumed != admitted:
                # Reapply the full accepted suffix on a copy. Do not trust the
                # runtime's dependency filter to establish that a read is current.
                current = deepcopy(engine.state)
                question, intent = engine.reads[0]
                for event in events[consumed:admitted]:
                    require(event.at <= end and event.source != "control")
                    current.apply(event)
                require(current.read(intent, question.value, end) == answer)
            engine.commit_reads([answer], at, end)
            engine.reads.extend(rest)
            frontier, at = admitted, end
        elif operation == "read":
            require(observer is not None and engine.reads and at == last and len(extra) == 1
                    and type(extra[0]) is int and extra[0] >= at)
            end = extra[0]
            # dispatch catches up again before it commits an obsolete answer. An
            # unconsumed packet stamped in the *same* millisecond may arrive later.
            require(i == len(events) or events[i].at >= end)
            require(engine.state.expiry is None or engine.state.expiry > end)
            require(engine.state.fresh_sample(at) == engine.state.fresh_sample(end))
            engine.commit_reads(engine.prepare_reads(at), at, end)
            at = end
        elif operation in ("take", "hold"):
            require(not extra and at == last and len(active) < engine.slots and engine.pending)
            allowed = not active or admit(engine.pending[0][2], tuple(job for job, _ in active.values()))
            require(allowed == (operation == "take"))
            if allowed:
                job = engine.take(at)
                if job:
                    require(submitted < len(attempts))
                    a = attempts[submitted]
                    job = recorded_job(job, a)
                    require(a["kind"] == job.kind and a["ready"] == job.ready
                            and a["keys"] == [e.key for e in job.events]
                            and a["input_sha256"] == prompt_hash(job.messages()))
                    if job.kind == "event":
                        require(a["schema_sha256"] == prompt_hash(job.response_schema()))
                    active[submitted] = (job, at)
                    submitted += 1
        elif operation == "finish":
            require(at == last and active and j < len(calls) and at == calls[j]["end"])
            require((parallel and len(extra) == 1 and type(extra[0]) is int) or (not parallel and not extra))
            ticket = extra[0] if parallel else j
            require(ticket in active)
            job, admitted = active.pop(ticket)
            require(admitted <= calls[j]["start"] <= at)
            a = attempts[ticket]
            published.append(a)
            reply = Reply(a["text"], a["first_ms"], a["usage"], a["finish_reason"])
            engine.finish(job, calls[j]["start"], at, reply)
            j += 1
        else:
            raise ValueError("unknown replay operation")
        last = at
    require(i == len(events) and j == len(calls) and not active and not engine.pending
            and not engine.reads and engine.timer() is None)
    if published:
        clock_bounds(calls, published, row.get("elapsed_ms"))
    require(outputs(engine) == row["run"])
    return outputs(engine)


def run_case(method, events, provider, remaining):
    engine = ClockTrace(create(method))
    meter = Meter(provider)
    error = None
    try:
        drive(events, meter, engine, max_calls=remaining)
    except Exception as exc:
        error = type(exc).__name__
    return dict(error=error, stream_sha256=fingerprint(events),
                run=outputs(engine), timeline=engine.timeline,
                **meter.evidence())


def run(path):
    if path.exists():
        raise FileExistsError(path)
    model = "llama3.1:8b"
    with session(model) as (port, info, proc, warnings):
        provider = LocalModel(model, port, timeout=60, structured=True)
        with path.open("x", encoding="utf-8", newline="\n") as f:
            write_line(f, kind="host", host=info, started=datetime.now(timezone.utc).isoformat(),
                       schema=True, temperature=0, max_tokens=256, clock=time.get_clock_info("perf_counter").implementation)
            start = time.perf_counter()
            try:
                warm(provider, f, "index")
                calls = 1
                write_line(f, kind="resident", resident=current_model(port, info["sha256"]),
                           runner_parallel=info["runner_parallel"])
                for repeat in range(2):
                    for i, name in enumerate(SCENES):
                        events = stream(name)
                        for m in order(i, repeat):
                            result = run_case(m, events, provider, BUDGET - calls)
                            calls += len(result["attempts"])
                            write_line(f, kind="trial", repeat=repeat, scene=name, **result)
                            if result["error"] or warnings or any(
                                    not a["usage"] or a["usage"][0] >= info["context"]
                                    or a["finish_reason"] is None for a in result["attempts"]):
                                raise RuntimeError("failed, truncated or unmetered request")
                        point = sample(proc, "cuda")
                        write_line(f, kind="checkpoint", repeat=repeat, scene=name, sample=point,
                                   resident=current_model(port, info["sha256"]),
                                   elapsed_s=round(time.perf_counter() - start, 3))
                        print("repeat", repeat + 1, name, "calls", calls, "temperature", point["temp_c"], flush=True)
                write_line(f, kind="complete", calls=calls, warnings=warnings, runner_parallel=info["runner_parallel"],
                           elapsed_s=round(time.perf_counter() - start, 3))
            except Exception as exc:
                write_line(f, kind="abort", error=type(exc).__name__, warnings=warnings)
                raise


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    run(p.parse_args().out)
