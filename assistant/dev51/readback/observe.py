"""Observe synthetic deliveries through the installed eventlab public API.

Use only artificial input. The clock is simulated. No model, expected answers,
scorer or case-specific rules are loaded. Each invocation creates a new directory.
"""
import argparse
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import re
import sys


def require(condition, message):
    if not condition:
        raise ValueError(message)


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                       allow_nan=False) + "\n").encode("utf-8")


def installed():
    from eventlab import replay, session

    prefix = Path(sys.prefix).resolve()
    for module in (session, replay):
        require(Path(module.__file__).resolve().is_relative_to(prefix),
                "use the interpreter with the installed package")
    return session, replay, version("agent-event-lab")


class Authority:
    """Keep the newest version known at the source, even ahead of delivery."""
    def __init__(self):
        self.latest = {}

    def update(self, account, key, seq, allowed=None):
        # None denotes delivery. Only an explicit decision can change permission
        # for a known version, including a version announced before delivery.
        require(type(seq) is int, "integer version required")
        require(allowed is None or type(allowed) is bool, "boolean decision required")
        previous = self.latest.get((account, key))
        if previous is None or seq > previous[0] or (seq == previous[0] and allowed is not None):
            self.latest[account, key] = (seq, True if allowed is None else allowed)

    def permits(self, account, key, seq):
        return self.latest.get((account, key)) == (seq, True)


@dataclass
class Trace:
    now: int = 0
    attempted: int = 0
    notes: list = field(default_factory=list)
    checks: list = field(default_factory=list)
    fallback: list = field(default_factory=list)


def observe(case, mode, method, allow_once=True, *, api=None, trace=None):
    session, replay, _ = installed() if api is None else api
    trace = Trace() if trace is None else trace
    require(mode == "bound" and method in ("rule_first", "focus"), "unknown mode or method")
    require(type(allow_once) is bool, "boolean allow_once required")
    require(isinstance(case, dict) and set(case) == {"id", "pair", "events"}, "case fields")
    require(isinstance(case["id"], str) and re.fullmatch("[a-z0-9]+", case["id"]), "case id")
    require(case["pair"] in ("a", "b", "c"), "pair")
    events = case["events"]
    require(isinstance(events, list) and events, "nonempty event list required")
    # Registration sees only account names. All source state changes occur in
    # step(), including revocations, before the *next* check at that clock time.
    names = sorted({e[2] for e in events if isinstance(e, list) and len(e) >= 3
                    and e[1] in ("mail", "authority") and isinstance(e[2], str)})
    authority = Authority()

    def checker(account):
        def check(key, seq, purpose):
            allowed = authority.permits(account, key, seq)
            trace.checks.append([trace.now, account, key, seq, purpose, allowed])
            return allowed
        return check

    class Combined(session.Mailboxes):
        def __init__(self):
            self.turns = self.gates = 0
            self.owner = session.OwnerInput(self)
            super().__init__({name: checker(name) for name in names}, explicit_recipients=True)

        def clock(self):
            return trace.now

        def step(self, action, *args):
            if action == "owner":
                text, = args
                require(isinstance(text, str), "owner text")
                self.turns += 1
                self.owner.post(self.turns, text)
            elif action == "organizer":
                name, = args
                require(isinstance(name, str), "gate name")
                self.gates += 1
                session.Source(self, "organizer").post("gate", self.gates, name)
            elif action in ("authority", "mail"):
                account, key, seq, flag, *rest = args
                require(isinstance(account, str) and isinstance(key, str), "account and key")
                require(type(flag) is bool, "boolean recipient or decision required")
                if action == "authority":
                    require(not rest, "unexpected authority arguments")
                    authority.update(account, key, seq, flag)
                    return
                text, = rest
                require(isinstance(text, str), "mail text")
                authority.update(account, key, seq)
                self.mailbox(account).post(key, seq, text, direct=flag)
            else:
                raise ValueError("unknown input channel")

        def pause(self, active, deadline):
            if active:
                for future in active:
                    future.result(timeout=4)
                return
            if trace.attempted == len(events):
                self.close()
                if deadline is not None:
                    require(deadline > trace.now, "stalled deadline")
                    trace.now = deadline
                return
            step = events[trace.attempted]
            require(isinstance(step, list) and len(step) >= 2, "event shape")
            at = step[0]
            require(type(at) is int and at >= trace.now and
                    (not trace.attempted or at > events[trace.attempted - 1][0]),
                    "event times must be strictly increasing nonnegative milliseconds")
            if deadline is not None and deadline < at:
                require(deadline > trace.now, "stalled deadline")
                trace.now = deadline
                return
            trace.now = at
            trace.attempted += 1
            self.step(*step[1:])

    def receive(note):
        trace.notes.append(asdict(note))
        return True

    def local_reply(job):
        require(job.kind == "chat", "only free chat has a fixed local reply")
        trace.fallback.append(job.events[0].value)
        return session.Reply("本次为本机固定答复。", finish_reason="stop")

    box = Combined()
    app = session.Session(box, method, slots=1, receiver=receive, allow_once=allow_once,
                          capture=True, track_mail=True, check_mail=None)
    summary = app.run(local_reply, max_calls=len(events))
    require(trace.attempted == len(events) and box.status()["complete"], "incomplete input")
    require(summary["visible"] == len(trace.notes), "receipt count")
    require(summary["received"] == sum(e[1] != "authority" for e in events), "arrival count")
    require(summary["calls"] == len(trace.fallback), "fixed reply count")
    record = None
    if not trace.fallback and app.events and app.events[-1]["at"] <= 60000:
        captured, info = replay.snapshot(app)
        record = {"events": [asdict(e) for e in captured], "record": info}
    row = dict(id=case["id"], pair=case["pair"], notes=trace.notes, summary=summary,
               simulated=True, checks=trace.checks, fallback=trace.fallback, replay=record is not None)
    return row, record


def run(src, mode, method, allow_once=True, *, api=None):
    api = installed() if api is None else api
    rows, records, errors = [], [], []
    total = 0
    for line_no, raw in enumerate(src.removeprefix(b"\xef\xbb\xbf").split(b"\n"), 1):
        if not raw.strip():
            continue
        index = total
        total += 1
        trace, case = Trace(), None
        try:
            case = json.loads(raw.decode("utf-8"))
            row, record = observe(case, mode, method, allow_once, api=api, trace=trace)
            row["index"] = index
            encoded([row, record])
        except Exception as exc:
            name = case.get("id") if isinstance(case, dict) else None
            errors.append(dict(index=index, line=line_no, id=name, exception=type(exc).__name__,
                               message=str(exc), at=trace.now, attempted=trace.attempted,
                               partial_notes=trace.notes, checks=trace.checks, fallback=trace.fallback))
        else:
            rows.append(row)
            records.append(record)
    require(total > 0 and len(rows) + len(errors) == total, "empty or incomplete batch")
    actual = dict(version=api[2], method=method, mode=mode, allow_once=allow_once,
                  input_sha256=sha256(src).hexdigest(), total=total, complete=len(rows),
                  incomplete=len(errors), rows=rows)
    return actual, records, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("out", type=Path, help="new output directory")
    parser.add_argument("mode", choices=("bound",))
    parser.add_argument("method", choices=("rule_first", "focus"))
    parser.add_argument("--allow-once", action=argparse.BooleanOptionalAction, default=True,
                        help="single lookup, on in this harness and off by default in the library")
    args = parser.parse_args()
    require(__debug__ and sys.flags.isolated, "run with -I and without -O")
    require(not args.out.exists(), "output already exists")
    actual, records, errors = run(args.input.read_bytes(), args.mode, args.method, args.allow_once)
    args.out.mkdir(exist_ok=False)
    for name, data in (("records.json", records), ("errors.json", errors), ("actual.json", actual)):
        raw = encoded(data)
        with (args.out / name).open("xb") as output:
            output.write(raw)
        print(name, sha256(raw).hexdigest())
    print(actual["total"], "total", actual["complete"], "complete", len(errors), "incomplete")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
