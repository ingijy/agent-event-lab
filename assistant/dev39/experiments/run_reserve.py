"""Test foreground admission with two workers and per-submission correlation."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import time

from eventlab.cli import fingerprint
from eventlab.model import LocalModel
from eventlab.runtime import dispatch, ReplayInput
from eventlab.triage import Review
from .host import session
from .mixed import Mixed, stream
from .record import Meter, write_line
from .run_guard import point
from .run_joint import outputs
from .run_live import Trace
from .run_mixed import prepare, SOURCE
from .run_roles import warm

CONDITIONS = (("priority", "open"), ("local", "chat"), ("filter", "open"), ("priority", "chat"),
              ("local", "open"), ("filter", "chat"), ("priority", "urgent"))
LIMIT = {"example": 110, "development": 600}


def gate(mode):
    if mode == "open":
        return lambda next_job, active: True
    if mode == "chat":
        return lambda next_job, active: next_job.kind == "chat" or all(j.kind == "chat" for j in active)
    if mode == "urgent":
        return lambda next_job, active: not isinstance(next_job, Review) or not any(
            isinstance(j, Review) for j in active)
    raise ValueError("unknown reservation")


class ParallelTrace(Trace):
    def __init__(self, engine, policy):
        super().__init__(engine)
        self.decide = gate(policy)
        self.tickets = {}
        self.submitted = 0

    def admit(self, candidate, active):
        allowed = self.decide(candidate, active)
        if not allowed:
            latest = self.timeline[-1]
            self.timeline.append(["hold", latest[2] if latest[0] in ("read", "read_one") else latest[1]])
        return allowed

    def take(self, at):
        job = super().take(at)
        if job is not None:
            self.tickets[id(job)] = self.submitted
            self.submitted += 1
        return job

    def finish(self, job, start, end, reply):
        self.timeline.append(["finish", end, self.tickets.pop(id(job))])
        self.inner.finish(job, start, end, reply)


def capture(model, events, role, arm, mode, allowance):
    meter = Meter(model)
    trace = ParallelTrace(Mixed(arm, role, slots=2), mode)
    error = None
    try:
        dispatch(ReplayInput(events), lambda job: meter(job, ticket=trace.tickets[id(job)]),
                 trace, max_calls=allowance, admit=trace.admit)
        if trace.tickets or trace.arrivals != events or trace.unstarted:
            raise ValueError("unfinished tasks")
    except Exception as exc:
        error = type(exc).__name__
    return dict(error=error, stream_sha256=fingerprint(events), run=outputs(trace),
                timeline=trace.timeline, **meter.evidence())


def schedule(sources):
    cases = [(d, 2*i+j, role, stream(sample["messages"])) for d, corpus in sources.items()
             for i, sample in enumerate(corpus) for j, role in enumerate(sample["profiles"])]
    queries = [e for e in cases[0][-1] if e.key == "q" and e.seq in (3, 5)]
    for n, (name, case, role, events) in enumerate(cases):
        if n in (0, len(cases)//2):
            yield "idle", n, "local", "open", "空载", queries
        j = n % len(CONDITIONS)
        order = CONDITIONS[j:] + CONDITIONS[:j]
        for arm, policy in (order[::-1] if name == "10" else order):
            yield name, case, arm, policy, role, events
    yield "idle", len(cases), "local", "open", "空载", queries


def run(mode, path, root):
    import psutil

    if path.exists():
        raise FileExistsError(path)
    if mode != "example" and Path(__file__).resolve().parents[1] in path.resolve().parents:
        raise ValueError("keep internal traces outside this worktree")
    sources = prepare(mode, root)
    name = "llama3.1:8b"
    with session(name, slots=2) as (port, host, proc, warnings):
        provider = LocalModel(name, port, timeout=45, structured=True)
        with path.open("x", encoding="utf-8", newline="\n") as f:
            start = time.perf_counter()
            write_line(f, kind="host", host=host, started=datetime.now(timezone.utc).isoformat(),
                       mode=mode, inputs={k: SOURCE[k][1] for k in sources}, temperature=0,
                       schema=True, max_tokens=256, protocol="vote", experiment="reserve")
            try:
                psutil.cpu_percent()
                warm(provider, f, "index")
                calls = 1
                for dataset, i, arm, policy, role, events in schedule(sources):
                    meta = dict(dataset=dataset, case=i, arm=arm, policy=policy)
                    before = point(port, host, proc, warnings)
                    write_line(f, kind="sample", **meta, **before)
                    if not before["valid"]:
                        raise RuntimeError("resource guard")
                    result = capture(provider, events, role, arm, policy, min(len(events), LIMIT[mode]-calls))
                    calls += len(result["attempts"])
                    write_line(f, kind="trial", **meta, **result)
                    if (result["error"] or result["run"]["invalid"] or warnings
                            or any(not a.get("usage") or a["finish_reason"] != "stop"
                                   or a["usage"][0] >= host["context"] for a in result["attempts"])):
                        raise RuntimeError("incomplete result")
                    print(dataset, i, arm, policy, calls, round(time.perf_counter()-start), flush=True)
                write_line(f, kind="complete", calls=calls, runner_parallel=host["runner_parallel"],
                           warnings=warnings, elapsed=round(time.perf_counter()-start, 3))
            except Exception as exc:
                write_line(f, kind="abort", error=type(exc).__name__, warnings=warnings)
                raise


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=LIMIT)
    p.add_argument("out", type=Path)
    p.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = p.parse_args()
    run(args.mode, args.out, args.root)
