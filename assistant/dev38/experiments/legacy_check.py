"""Cross-check the existing engine on the same group texts, without loading any targets."""
import argparse
from pathlib import Path

from eventlab.cli import fingerprint
from eventlab.domain import Event
from eventlab.feeds import stream
from eventlab.model import LocalModel
from eventlab.runtime import Engine, drive, simulate
from eventlab.triage import admitted, feed
from .corpus import inputs
from .host import current_model, session
from .record import Meter, write_line
from .run_roles import EXAMPLE, warm

LEGACY = ("rule_first", "delta", "hybrid")


def role_events(stream, profile):
    role = stream["profiles"][profile]
    rule = Event(0, "control", "pref", 1, "关注群里关于" + role + "的请求")
    return [rule, *feed(stream["messages"])]


def check_gate(stream, profile):
    role = stream["profiles"][profile]
    rows = role_events(stream, profile)
    notices = simulate(rows, method="rule_first")["notifications"]
    expected = {f"group/m-{i}" for i, text in enumerate(stream["messages"]) if admitted(text, role)}
    if {n["key"] for n in notices} != expected:
        raise ValueError("rule-only estimate differs from existing control path")
    return expected


def capture(f, method, provider, events, case, *, task="roles"):
    engine = Engine(method)
    if task == "roles":
        engine.state.apply(Event(0, "organizer", "gate", 1, "东门"))
    meter = Meter(provider)
    try:
        drive(events, meter, engine, max_calls=len(events) + 2)
    except Exception as exc:
        write_line(f, kind="abort", error=type(exc).__name__, case=case, policy=method, **meter.evidence())
        raise
    run = engine.out
    write_line(f, kind=task, policy=method, case=case, input_hash=fingerprint(events),
               alerts=run["notifications"], chats=run["chats"], invalid=run["invalid"],
               receipts=run["calls"], digests=run["digests"], **meter.evidence())


def run(observations, path, name):
    streams, digest = inputs(observations)
    if path.exists():
        raise FileExistsError(path)
    with session(name) as (port, info, _, warnings):
        model = LocalModel(name, port, timeout=60, structured=True)
        with path.open("x", encoding="utf-8", newline="\n") as out:
            write_line(out, kind="host", host=info, input_sha256=digest, structured=True)
            warm(model, out, "index")
            for i, source in enumerate(streams):
                for profile in (0, 1):
                    check_gate(source, profile)
                    k = 2 * i + profile
                    order = LEGACY[k % 3:] + LEGACY[:k % 3]
                    for m in order:
                        capture(out, m, model, role_events(source, profile), k)
                    print("checked legacy case", k + 1, flush=True)
            for count in (8, 5000):
                for method in ("hybrid", "rule_first"):
                    capture(out, method, model, stream("flood", burst=count, duplicate=0), count, task="flood")
            write_line(out, kind="complete", warnings=warnings, resident=current_model(port, info["sha256"]),
                       runner_parallel=info["runner_parallel"])


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--inputs", type=Path, default=EXAMPLE)
    p.add_argument("--model", default="llama3.1:8b")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    run(args.inputs, args.out, args.model)
