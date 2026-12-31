"""Evaluate trusted text against a fixed, declared device catalogue.

Policy and targets are never passed through the same API. Each utterance
starts a new session. The result includes receipts, follow-up settings and
subsequent user-facing consequences, including unsupported requests.
"""
from pathlib import Path
from hashlib import sha256
import argparse
import json
import re

from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.ingress import LiveInbox


class Clock(LiveInbox):
    now = 0
    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.actions and (deadline is None or self.actions[0][0] <= deadline):
            self.now, op = self.actions.pop(0)
            op()
        elif deadline is not None:
            self.now = max(self.now, deadline)
        else:
            self.close()


def trial(specs, initial, text):
    # Only public registration, initial value and a single turn reach the SDK.
    box, notes, checks = Clock(), [], []
    def permit(alias, op, limit, reading):
        checks.append((box.now, alias, op, limit))
        return True
    def receive(note):
        notes.append(dict(ms=box.clock(), kind=note.kind, origin=note.origin, text=note.text))
        return True
    ranges = {k: (p.low+1, p.maximum) for k,p in specs.items()}
    app = MeterSession(box, specs, warning_ranges=ranges, warning_gate=permit,
                       receiver=receive, merge_ms=0, on_chat_limit="report")
    person = MeterOwner(box)
    ports = {k: app.open(k) for k in specs}
    plan = []
    for i, (k, spec) in enumerate(specs.items(), 1):
        plan.append((i, f"预警 {k} <= {initial} {spec.unit}"))
    turn = len(plan) + 1
    plan.append((turn, text))
    for k in specs:
        plan.append((len(plan)+1, f"预警 {k} 查看"))
    box.actions = [(n, lambda n=n,v=v: person.post(n,v)) for n,v in plan]
    # Probe the first eligible value, then the original host threshold. Both
    # points are derived from the public spec, never from a target answer.
    offered = []
    at = len(plan) + 2
    for k, p in specs.items():
        # Descending sweep across the initial and any spoken numeric
        # boundaries, including the neighbours of a strict inequality.
        values = {p.low, p.low+1, p.maximum}
        for point in [initial, *map(int, re.findall(r"[0-9]{1,19}", text)[:16])]:
            values.update(v for v in (point-1, point, point+1) if p.low <= v <= p.maximum)
        for seq, value in enumerate(sorted(values, reverse=True), 1):
            box.actions.append((at,lambda a=k,n=seq,v=value:ports[a].post(n,box.now,v)))
            offered.append((at,k,seq,value))
            at += 2
    summary = app.run(None, max_calls=0)
    before = {k:v for t,k,op,v in checks if t<turn and op=="set"}
    after = {k:v for t,k,op,v in checks if t>turn and op=="show"}
    if not (before == dict.fromkeys(specs, initial) and after.keys() == specs.keys()):
        raise ValueError("cannot establish common initial state and final readback")
    old = [(op,k,v) for t,k,op,v in checks if t==turn]
    notices = [n["text"] for n in notes if n["ms"]==turn and n["kind"]!="chat"]
    clears = [k for k in specs if after[k] is None]
    if len(old)==1:
        action, alias, limit = old[0]
    elif not old and len(clears)==1:
        action, alias, limit = "clear", clears[0], None
    elif not old and before==after:
        action, alias, limit = "no_change", None, None
    else:
        action, alias, limit = "ambiguous", None, None
    received = {k:[] for k in specs}
    for n in notes:
        if n["kind"]=="push":
            options = [(k,seq) for t,k,seq,v in offered if t==n["ms"] and specs[k].name in n["text"]]
            if len(options)!=1:
                raise ValueError("unmatched push")
            k,seq = options[0]
            received[k].append([seq,"early" if "个人预警" in n["text"] else "base"])
    return dict(request=text, before=before, after=after, seen=received, summary=summary, turn=turn,
                steps=offered, observed=dict(action=action, alias=alias, limit=limit),
                notes=notices, receipts=notes)


def judge(row, case):
    desired = dict(row["before"])
    act, alias, value = case["action"], case.get("alias"), case.get("limit")
    if act=="set":
        desired[alias]=value
    elif act=="clear":
        desired[alias]=None
    elif act not in ("show","no_change"):
        raise ValueError("unexpected objective")
    actual = row["observed"]
    visible = " ".join(row["notes"])
    recognized = actual["action"]==act and (act=="no_change" or actual["alias"]==alias)
    applied = row["after"]==desired
    expected = {}
    for k,v in desired.items():
        sweep = [(seq,n) for _,alias0,seq,n in row["steps"] if alias0==k]
        base = sweep[-1][0]
        above = [seq for seq,n in sweep[:-1] if v is not None and n<=v]
        expected[k] = ([[above[0],"early"]] if above else []) + [[base,"base"]]
    outcome = row["seen"]==expected
    if act=="no_change":
        useful = any(s in visible for s in ("设置未变","未改设置","没有改设置","没有更改","设置没有改变"))
    elif act in ("set","show"):
        useful = "预警" in visible and str(desired[alias]) in visible
    else:
        useful = "撤销" in visible
    return dict(action=recognized, state=applied, received=outcome, receipt=useful,
                wrong_write=not applied and row["after"]!=row["before"],
                ok=recognized and applied and outcome and useful)


def run(p):
    data = p.read_bytes()
    doc = json.loads(data)
    specs = {k:MeterSpec(**v) for k,v in doc["specs"].items()}
    rows = [trial(specs, doc["initial"], c["text"]) for c in doc["cases"]]
    for c,r in zip(doc["cases"],rows):
        r["target"] = {k:c.get(k) for k in ("action","alias","limit")}
        r["result"] = judge(r,c)
    return dict(input=sha256(data).hexdigest(), count=len(rows), passed=sum(r["result"]["ok"] for r in rows),
                wrong=sum(r["result"]["wrong_write"] for r in rows), rows=rows)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    args=parser.parse_args()
    print(json.dumps(run(args.file),ensure_ascii=False,indent=2))
