"""Offline acquisition. Inspect this file first. No expected results loaded."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent
POLICIES = ("rule_first", "focus")
SOURCES = ("group", "inbox", "organizer", "screen", "probe")


def plan(spec, params):
    batches = {}
    for at, channel, *fields in spec["steps"]:
        data = [params[x[1:]] if isinstance(x, str) and x.startswith("$") else x
                for x in fields]
        if channel == "samples":
            interval, count, first, value = data
            for j in range(count):
                batches.setdefault(at + interval*j, []).append(
                    ["probe", "case", first+j, value])
        elif channel == "owner" and data == [None]:
            continue
        elif channel in ("host", "owner", *SOURCES):
            batches.setdefault(at, []).append([channel, *data])
        else:
            raise ValueError("unknown data channel")
    if not batches or not 0 <= min(batches) <= max(batches) < spec["end"] <= 60000:
        raise ValueError("invalid time span")
    batches[spec["end"]] = []
    return sorted(batches.items())


def acquire(spec, method, enabled, trace):
    from eventlab.ingress import LiveInbox
    from eventlab.session import MailMessage, OwnerInput, Session, Source

    host = {}

    class Timeline(LiveInbox):
        now = 0
        owner_seq = 0
        ticks = 0

        def __init__(self):
            super().__init__()
            self.person = OwnerInput(self)
            self.sources = {s: Source(self, s) for s in SOURCES}
            self.schedule = iter(spec)
            self.step = next(self.schedule)
            self.advance()

        def clock(self):
            return self.now

        def advance(self):
            self.now, rows = self.step
            for channel, *args in rows:
                if channel == "host":
                    key, current, read, push, former, invalidate = args
                    host[key] = current, read, push, former, invalidate
                    trace.append(dict(event="host", at=self.now, data=args))
            for channel, *args in rows:
                if channel == "host":
                    continue
                if channel == "owner":
                    self.owner_seq += 1
                    obj = self.person.post(self.owner_seq, *args)
                else:
                    obj = self.sources[channel].post(*args)
                trace.append(dict(event="input", at=self.now, accepted=obj.at,
                                  source=channel, data=args))
            self.step = next(self.schedule, None)
            if self.step is None:
                self.close()

        def pause(self, active, deadline):
            self.ticks += 1
            if active or self.ticks > 5000:
                raise RuntimeError("unexpected model work or stalled clock")
            if self.step and (deadline is None or self.step[0] <= deadline):
                self.advance()
            elif deadline is not None and deadline > self.now:
                self.now = deadline
            elif self.step:
                raise RuntimeError("clock cannot advance")

    box = Timeline()

    def check(key, seq, purpose):
        result = False
        if key in host:
            current, read, push, former, invalidate = host[key]
            if purpose == "invalidate" and former is not None and seq in (former, current):
                result = invalidate
            elif seq == current and purpose in ("read", "push"):
                result = read if purpose == "read" else push
        trace.append(dict(event="check", at=box.now, key=key, seq=seq, purpose=purpose,
                          result=result, allowed=result is True))
        if result == "error":
            raise OSError("synthetic host unavailable")
        return result  # Deliberately preserve non-boolean values.

    def receive(note):
        row = dict(event="write", at=note.at, clock=box.now, admitted=note.admitted,
                   kind=note.kind, label=note.label, text=note.text)
        if isinstance(note, MailMessage):
            row.update(reference=note.reference, mail_status=note.mail_status)
        trace.append(row)
        return True

    options = {"check_mail": check} if enabled else {}
    app = Session(box, method=method, slots=1, receiver=receive, window=400,
                  track_mail=True, allow_once=True, **options)
    stats = app.run(None, max_calls=0)
    return {k: stats[k] for k in ("received", "visible", "calls", "alerts", "answers",
                                   "conflicts", "unrecognized", "retried_personal")
            if k in stats}


def main():
    p = argparse.ArgumentParser(description="合成输入采集。仅限已安装包的隔离解释器。")
    p.add_argument("tag", help="新实收短编号，1 至 32 个英文、数字、下划线或短横线")
    tag = p.parse_args().tag
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", tag):
        p.error("invalid id")
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        p.error("use -I -B")
    data = ROOT / "input.json"
    if str(ROOT).replace("\\", "/").startswith("//") or data.is_symlink():
        p.error("local data file required")
    raw = data.read_bytes()
    spec = json.loads(raw)
    cases = [(c["id"], plan(spec, c)) for c in spec["cases"]]
    dest = ROOT / ("raw-" + tag + ".jsonl")
    failures = 0
    with dest.open("x", encoding="utf-8", newline="\n") as out:
        for method in POLICIES:
            for enabled in (False, True):
                for key, schedule in cases:
                    record = dict(case=key, method=method, enabled=enabled,
                                  input_sha256=sha256(raw).hexdigest(),
                                  python=sys.version.split()[0], trace=[])
                    try:
                        record["stats"] = acquire(schedule, method, enabled, record["trace"])
                    except Exception as exc:
                        failures += 1
                        record["error"] = [type(exc).__name__, str(exc)]
                    out.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
                    out.flush()
    print(f"{dest.name}  records={4*len(cases)}  runtime_errors={failures}")
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
