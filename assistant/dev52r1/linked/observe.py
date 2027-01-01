"""Drive from public input only. Does not load the judge, expected steps or future state."""
import argparse
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
import json
import runpy

from eventlab import replay
from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.hub import EventHub, Feed
from eventlab.session import OwnerInput, Session

HERE = Path(__file__).resolve().parent
TICK = 240  # local simulated ms, enough for one completed merge before next step
COMMAND = {"pause": "暂停事项提醒", "resume": "恢复全部事项提醒"}


class Clock:
    now = 0
    step = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if active:
            raise RuntimeError("Unexpected provider work")
        if self.due(self.now):
            return
        if deadline is not None and deadline < self.step * TICK:
            if deadline <= self.now:
                raise RuntimeError("Clock stalled")
            self.now = deadline
            return
        self.now = self.step * TICK
        try:
            row = next(self.source_rows)
        except StopIteration:
            self.close()
            return
        self.step += 1
        self.accept(row)


class Projected(Clock, EventHub):
    pass


class Direct(Clock, AssignmentInbox):
    pass


def manual_feed():
    # Only the installed dev51 interface is required. Host maintains two maps,
    # rejects late packets and explicitly locates every affected job.
    adapter = runpy.run_path(str(HERE / "role_feed.py"))
    jobs, duty = {}, {}
    def allow(who, key, rev, purpose):
        return who == "me" and purpose in ("read", "push", "invalidate")
    feed = adapter["make_feed"](jobs.get, duty.get, allow)
    box = Projected("me", {"site": feed})
    port = box.port("site")
    def accept(row):
        post, rev = (row["scope"], row["role"]), row["version"]
        if row["type"] == "roster":
            if post in duty and duty[post].revision >= rev:
                return
            duty[post] = adapter["Duty"](rev, row["holder"])
            port.refresh([key for key, item in jobs.items() if item.post == post and not item.done])
        elif row["type"] == "job":
            key = row["id"]
            if key in jobs and jobs[key].revision >= rev:
                return
            jobs[key] = adapter["Job"](rev, post, row["text"], done=not row["open"])
            port.notify(key)
        else:
            raise ValueError("Unknown event")
    box.accept = accept
    return box


def joined():
    from eventlab.duties import DutyBoard
    def allow(person, facts, purpose):
        return person == "me" and purpose in ("read", "push", "invalidate")
    board = DutyBoard(allow)
    box = Projected("me", {"site": board.feed})
    board.bind(box, "site")
    def accept(row):
        scope, role, v = row["scope"], row["role"], row["version"]
        if row["type"] == "roster":
            board.roster(scope, role, v, row["holder"])
        elif row["type"] == "job":
            board.job(row["id"], v, scope, role, row["text"], state="open" if row["open"] else "done")
        else:
            raise ValueError("Unknown event")
    box.accept = accept
    return box


def assigned(project, route):
    rows, versions = {"a": {}, "b": {}}, {}
    rights = {}
    def feed(name):
        def permit(who, key, ver, purpose):
            return (who == "me" and rights.get((name, key, ver, purpose)) is True)
        return Feed(rows[name].get, permit) if project else rows[name].get
    box = (Projected if project else Direct)("me", {k: feed(k) for k in rows})
    keyboard = OwnerInput(box)

    def accept(row):
        op = row["op"]
        if op in COMMAND:
            keyboard.work(box.step, COMMAND[op])
            return
        if op != "set":
            raise ValueError("Unknown operation")
        source, key, to = row["source"], row["key"], row["to"]
        index = source, key
        ver = versions[index] = versions.get(index, 0) + 1
        grants = dict(read=to == "me", push=to == "me", invalidate=row["invalidate"])
        if project:
            for purpose, flag in grants.items():
                rights[source, key, ver, purpose] = flag
            rows[source][key] = dict(version=ver, text=row["text"],
                                     participants=() if to == "closed" else (to,),
                                     state="done" if to == "closed" else "open")
            port = box.port(source)
        else:
            rows[source][key] = Assignment(ver, None if to == "closed" else to,
                "done" if to == "closed" else "active", row["text"], **grants)
            port = box.tasks(source)
        if route == "notify":
            port.notify(key)
        elif route == "refresh":
            port.refresh([key])
        else:
            raise ValueError("Unknown route")
    box.accept = accept
    return box


def accounts(rows):
    # Bound source-local keys from external IDs by *first observation*. They
    # never enter the body and contain neither a person nor a predicted answer.
    seen = {}
    for row in rows:
        if row.get("type") == "job":
            mapped = seen.setdefault(row["id"], "k" + str(len(seen) + 1))
            row = dict(row, id=mapped)
        yield row


def sdk(steps, kind, *, route="notify", group=True, method="focus"):
    if kind in ("board", "manual"):
        box = joined() if kind == "board" else manual_feed()
        box.source_rows = accounts(steps)
    elif kind in ("assignment", "projected"):
        box = assigned(kind == "projected", route)
        box.source_rows = iter(steps)
    else:
        raise ValueError("Unknown adapter")
    receipts = []
    def write(note):
        receipts.append(dict(asdict(note), written=box.clock()))
        return True
    app = Session(box, method=method, receiver=write, work="local", track_mail=True,
                  capture=True, window=60, group_resume=group)
    summary = app.run(None, max_calls=0)
    events, log = replay.snapshot(app)
    if summary["calls"] or box.step != len(steps) or summary != replay.verify(events, log):
        raise RuntimeError("Incomplete input, unexpected cost or replay discrepancy")
    return dict(receipts=receipts, replayed=replay.digest(log), events=log["events"],
                received=summary["received"], calls=summary["calls"])


def table(steps, name):
    receipts = []
    def write(i, message):
        receipts.append(dict(message, at=i*TICK, written=i*TICK))
        return True
    runpy.run_path(str(HERE / name))["run"](iter(steps), write)
    return dict(receipts=receipts, calls=0, received=len(steps))


def collect(path, strategy, *, route="notify", group=True, method="focus"):
    raw = path.read_bytes()
    scenarios = json.loads(raw)
    if type(scenarios) is not list or not scenarios or len(scenarios) > 200:
        raise ValueError("Supply a list of synthetic scenarios")
    trials = {}
    for case in scenarios:
        key, steps = case["id"], case["steps"]
        if key in trials or type(steps) is not list or not 1 <= len(steps) <= 200:
            raise ValueError("Use unique scenarios with 1–200 steps")
        if strategy in ("table", "simple"):
            trials[key] = table(steps, strategy + ".py")
        else:
            trials[key] = sdk(steps, strategy, route=route, group=group, method=method)
    return dict(input=sha256(raw).hexdigest(), strategy=strategy, route=route,
                method=method, group=group, tick_ms=TICK, runs=trials,
                version=version("agent-event-lab") if strategy not in ("table", "simple") else None)


def save(output, record):
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("input", type=Path)
    parser.add_argument("strategy", choices=("board", "manual", "table", "simple", "assignment", "projected"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--route", choices=("notify", "refresh"), default="notify")
    parser.add_argument("--single", action="store_true", help="Use independent first correction")
    parser.add_argument("--method", choices=("rule_first", "focus"), default="focus")
    args = parser.parse_args()
    save(args.output, collect(args.input, args.strategy, route=args.route, group=not args.single, method=args.method))
