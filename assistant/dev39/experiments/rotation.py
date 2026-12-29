"""Change only the order of eight public teaching messages. No event clock or chat."""
import argparse
import json
from pathlib import Path

from eventlab.model import LocalModel
from eventlab.triage import LIMIT, PROTOCOLS, ReviewEngine, feed
from .analyze_roles import check, targets
from .corpus import data, inputs
from .host import current_model, session
from .record import Meter, cost, fingerprint, write_line
from .run_roles import EXAMPLE, sample, warm


def order():
    first = [(p, role, shift) for shift in range(LIMIT) for role in (0, 1) for p in PROTOCOLS]
    for r, sequence in enumerate((first, reversed(first))):
        for p, role, shift in sequence:
            yield r, p, role, shift


def job_for(stream, protocol, role, shift):
    engine = ReviewEngine("window", stream["profiles"][role], protocol=protocol)
    original = stream["messages"][:LIMIT]
    texts = original[shift:] + original[:shift]
    events = [e for e in feed(texts) if e.source == "group"]
    for e in events:
        engine.arrive(e)
    return engine.take(events[-1].at)


def decisions(job, call, shift):
    check(call["input_sha256"] == fingerprint(job.messages())
          and call["schema_sha256"] == fingerprint(job.response_schema()), "wrong prompt")
    check(call["usage"] and call["finish_reason"] == "stop" and not call.get("error"), "failed rotation")
    chosen = job.select(call["text"])
    return {(i + shift) % LIMIT for i, c in enumerate(job.cards) if c in chosen}


def run(model, path):
    (stream,), digest = inputs(EXAMPLE)
    if path.exists():
        raise FileExistsError(path)
    with session(model) as (port, info, proc, warnings):
        provider = LocalModel(model, port, timeout=60, structured=True)
        with path.open("x", encoding="utf-8", newline="\n") as f:
            write_line(f, kind="host", host=info, input_sha256=digest)
            warm(provider, f, "index")
            for r, p, role, shift in order():
                job = job_for(stream, p, role, shift)
                meter = Meter(provider)
                try:
                    meter(job)
                finally:
                    write_line(f, kind="rotation", repeat=r, protocol=p, role=role, shift=shift,
                               **meter.evidence())
                decisions(job, meter.calls[0], shift)
                if warnings:
                    raise RuntimeError("input truncated")
                if (r == 0 and shift == LIMIT - 1 and p == PROTOCOLS[-1] and role == 1) or (
                        r == 1 and shift == 0 and p == PROTOCOLS[0] and role == 0):
                    write_line(f, kind="checkpoint", sample=sample(proc, "cuda"),
                               resident=current_model(port, info["sha256"]))
            write_line(f, kind="complete", warnings=warnings, runner_parallel=info["runner_parallel"])


def summarize(path):
    (stream,), digest = inputs(EXAMPLE)
    (truth,), _ = data(EXAMPLE.with_name("example-answers.json"))
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
    check(rows[0]["kind"] == "host" and rows[0]["input_sha256"] == digest and
          rows[-1]["kind"] == "complete" and rows[-1]["runner_parallel"] == [1]
          and not rows[-1]["warnings"], "incomplete or different run")
    labels = [positions & set(range(LIMIT)) for positions in targets(stream["messages"], truth)]
    calls = [t for t in rows if t["kind"] == "rotation"]
    check([(t["repeat"], t["protocol"], t["role"], t["shift"]) for t in calls] == list(order()),
          "missing, changed or repeated trials")
    report = {}
    for protocol in PROTOCOLS:
        picks, attempts = {}, []
        for t in calls:
            if t["protocol"] != protocol:
                continue
            k, r, s = t["role"], t["repeat"], t["shift"]
            a, = t["attempts"]
            attempts.append(a)
            picks[r, k, s] = decisions(job_for(stream, protocol, k, s), a, s)
        patterns = {}
        for k in (0, 1):
            for i in range(LIMIT):
                patterns[f"{k}-{i + 1}"] = [
                    "".join("1" if i in picks[r, k, s] else "0" for s in range(LIMIT)) for r in (0, 1)]
        flips = [sum(len(set(bits[r])) > 1 for bits in patterns.values()) for r in (0, 1)]
        repeats = sum(len(picks[0, k, s] ^ picks[1, k, s]) for k in (0, 1) for s in range(LIMIT))
        correct = total = 0
        for i in labels[0] ^ labels[1]:
            for r in (0, 1):
                for s in range(LIMIT):
                    total += 1
                    correct += all((i in picks[r, k, s]) == (i in labels[k]) for k in (0, 1))
        report[protocol] = dict(
            **cost(attempts), bits=patterns, flipped=flips, repeat_disagreement=repeats,
            repeat_items=2 * LIMIT ** 2, contrast_pairs=total, correct_both=correct,
            tp=sum(len(v & labels[k]) for (_, k, _), v in picks.items()),
            fp=sum(len(v - labels[k]) for (_, k, _), v in picks.items()),
            fn=sum(len(labels[k] - v) for (_, k, _), v in picks.items()))
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("path", type=Path)
    p.add_argument("--run", choices=["llama3.1:8b", "llama3.2:latest"])
    args = p.parse_args()
    if args.run:
        run(args.run, args.path)
    print(json.dumps(summarize(args.path), indent=2))
