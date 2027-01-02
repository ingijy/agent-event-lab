"""Public SDK only. Replay each prefix from scratch to observe state without interrupting the conversation."""
from pathlib import Path
from hashlib import sha256
from importlib.metadata import version
import argparse
import json
import re
from eventlab import replay
from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.mailboxes import Mailboxes


class Clock(Mailboxes):
    def __init__(self):
        super().__init__({"inbox": lambda *_: False}, explicit_recipients=True)
        self.t = 0
        self.plan = []

    def clock(self):
        return self.t

    def pause(self, active, deadline):
        if self.due(self.t):
            return
        if self.plan and (deadline is None or self.plan[0][0] <= deadline):
            self.t, call = self.plan.pop(0)
            call()
        elif deadline is not None:
            self.t = max(deadline, self.t)
        else:
            self.close()


def prefix(specs, rows, allow):
    source = Clock()
    receipts, checks = [], []
    bounds = {k:(s.low+1, s.maximum) for k,s in specs.items()}

    def authorize(alias, op, limit, reading):
        checks.append([source.clock(), alias, op, limit])
        return op != "set" or allow

    def receive(note):
        receipts.append(dict(at=source.clock(), kind=note.kind, text=note.text,
                             owner=getattr(note, "owner_key", None), seq=getattr(note, "input_seq", None)))
        return True

    app=MeterSession(source, specs, receiver=receive, warning_ranges=bounds, warning_gate=authorize,
                     on_chat_limit="report", merge_ms=0, window=5, track_mail=True, capture=True)
    points={k:app.open(k) for k in specs}
    people={k:MeterOwner(source, k) for k in ("owner","other","inspect")}
    counts={name:0 for name in people}
    mail=source.mailbox("inbox")
    last = 0
    for when,who,phrase in rows:
        if not (type(when) is int and last<when<57000 and who in ("owner","other","mail")):
            raise ValueError("unexpected turn")
        last=when
        if who=="mail":
            source.plan.append((when,lambda v=phrase,k="n"+str(when):mail.post(k,1,v,direct=False)))
        else:
            counts[who]+=1
            source.plan.append((when,lambda k=who,n=counts[who],v=phrase:people[k].post(n,v)))
    t=last+10
    for index,key in enumerate(specs,1):
        source.plan.append((t,lambda k=key,i=index:people["inspect"].post(i,"预警 "+k+" 查看")))
        t+=2
    probes=[]
    # All numeric candidate boundaries are derived from the checks the host
    # actually received. No target answers or case ids enter Session.
    def sweep():
        at=source.t+1
        for key,spec in specs.items():
            levels={spec.maximum,spec.low+1,spec.low}
            for _,alias,op,bound in checks:
                if op=="show" and alias==key and bound is not None:
                    levels.add(bound)
                    if bound<spec.maximum:
                        levels.add(bound+1)
            for seq,value in enumerate(sorted(levels,reverse=True),1):
                source.plan.append((at,lambda k=key,i=seq,x=value:points[k].post(i,source.t,x)))
                probes.append([at,key,seq,value])
                at+=2
    source.plan.append((t,sweep))
    summary=app.run(None,max_calls=0)
    if replay.verify(*replay.snapshot(app))!=summary:
        raise ValueError("replay disagrees")
    reads={k:b for at,k,op,b in checks if op=="show" and at>last}
    if set(reads)!=set(specs):
        raise ValueError("incomplete public readback")
    return dict(requests=rows, receipts=receipts, checks=checks, summary=summary, probes=probes,
                current={k:v for k,v in reads.items() if v is not None})


def evaluate(record, specs, target, ask):
    at,who,_=record["requests"][-1]
    visible=[n for n in record["receipts"] if n["at"]==at and n["kind"]=="control"
             and n["owner"]==who and n["seq"]==sum(p[1]==who for p in record["requests"])]
    reply=[n["text"] for n in visible]
    held=any("设置未变" in t for t in reply)
    expected=[]
    for k,spec in specs.items():
        data=[(ms,n) for ms,key,_,n in record["probes"] if key==k]
        valid=[(ms,n) for ms,n in data if spec.low<n<=target.get(k,spec.low)]
        if k in target:
            if valid:
                expected.append((k,"early",*valid[0]))
            else:
                expected.append((k,"early",-1,target[k]))
        expected.append((k,"base",*data[-1]))
    received=[]
    for n in record["receipts"]:
        if n["kind"]!="push":
            continue
        rows=[(key,num) for ms,key,_,num in record["probes"]
              if ms==n["at"] and specs[key].name in n["text"]
              and re.search(r"(?<![0-9])"+str(num)+r" *"+re.escape(specs[key].unit)+r"(?=[，。 ,]|$)",n["text"])]
        if len(rows)!=1:
            received.append(("unexpected",n["text"]))
            continue
        key,num=rows[0]
        received.append((key,"early" if "个人预警" in n["text"] else "base",n["at"],num))
    return dict(state=record["current"]==target, receipts=expected==received, explains_hold=held if ask else None,
                reply=reply, expected=expected, received=received)


def collect(path):
    data=path.read_bytes()
    doc=json.loads(data)
    specs={k:MeterSpec(**v)for k,v in doc["specs"].items()}
    results=[]
    for case in doc["cases"]:
        raw=[prefix(specs,case["steps"][:i],case["allow"])for i in range(1,len(case["steps"])+1)]
        grades=[evaluate(rec,specs,target,i in case["clarify"])for i,(rec,target) in
                enumerate(zip(raw,case["expected"],strict=True),1)]
        ok=all(g["state"] and g["receipts"] and g["explains_hold"] is not False for g in grades)
        results.append(dict(id=case["id"],observations=raw,checks=grades,passed=ok))
    return dict(input=sha256(data).hexdigest(),version=version("agent-event-lab"),cases=len(results),
                steps=sum(len(k["checks"]) for k in results),passed=sum(k["passed"] for k in results),
                results=results)


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("cases",type=Path)
    ap.add_argument("destination",type=Path)
    args=ap.parse_args()
    if args.destination.exists():
        raise SystemExit("请给出新的输出文件。")
    result=collect(args.cases)
    with args.destination.open("x",encoding="utf8",newline="\n") as out:
        print(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2),file=out)
    print(result["version"],result["passed"],"/",result["cases"],"组状态和实收，澄清内容需另看实际回执。")
