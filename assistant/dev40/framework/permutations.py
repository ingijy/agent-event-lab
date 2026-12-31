"""Change field names, subjects, principals, transport and event order outside the installed package."""
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import version
from itertools import product
from pathlib import Path
from random import Random
from secrets import token_hex
import argparse
import json
import sys

from eventlab import replay
from eventlab.hub import EventHub, Feed
from eventlab.session import OwnerInput, Session


def identifier(rand):
    return "k"+format(rand.getrandbits(64),"016x")


def trial(rng, relation, fulfilled, soon, filtered, rights, shape, order, ask):
    subject, status, owner, peer, key = [identifier(rng)for _ in range(5)]
    # Transport-only definitions. These random business names do not appear in the framework.
    rolemap = {n:identifier(rng)for n in ("version","text","participants","completed_by","requires","due")}
    parentmap = {n:identifier(rng)for n in ("version","state")}
    state_open,state_done = identifier(rng),identifier(rng)
    membership = [peer] if relation=="outside" else [owner,peer]
    signed = [owner] if relation=="completed" else []
    marker = identifier(rng)
    facts = {"version":rng.randint(1,100_000),"text":marker+" /开", "participants":membership,
             "completed_by":signed,"requires":[[status,key]],"due":0 if soon else 86400000}
    parent = {"version":rng.randint(1,100_000),"state":state_done if fulfilled else state_open}
    if shape=="mapped":
        facts={rolemap[k]:v for k,v in facts.items()}
        facts.update(urgent=not soon,participants=[owner],state="done",read=True,push=True,
                     action="alert",text="must-not-leak")
        parent={parentmap[k]:v for k,v in parent.items()}
    else:
        rolemap={}
        parentmap={name:name for name in parentmap}
    def permit(user,k,v,purpose):
        return user==owner and k==key and purpose in rights
    box=EventHub(owner,{
        status:Feed({key:parent}.get,lambda u,k,v,p:p=="status",columns=parentmap,
                    states={state_open:"open",state_done:"done"}),
        subject:Feed({key:facts}.get,permit,columns=rolemap)},lead_ms=500)
    owner_input=OwnerInput(box)
    if filtered:owner_input.work(1,"只提醒急事")
    for name in ([subject,status] if order=="reverse" else [status,subject]):
        port=box.port(name)
        if shape=="mapped":port.refresh([key,key])
        else:port.notify(key)
        port.notify(key)
    if ask:owner_input.work(2,"查看待办")
    box.close()
    notes=[]
    session=Session(box,track_mail=True,work="local",window=2,capture=True,
                    slots=1 if order=="forward"else 2,receiver=lambda m:notes.append(m)is None)
    summary=session.run(None,max_calls=0)
    assert replay.verify(*replay.snapshot(session))==summary
    # No labels in ingestion. The independent oracle works only on the design factors.
    actionable = relation=="remaining" and fulfilled
    should_read = actionable and ask and "read" in rights
    should_push = actionable and "push" in rights and (soon or not filtered) and not should_read
    expected = [int(should_read),int(should_push),int(ask and relation=="remaining" and not fulfilled and "read" in rights)]
    seen = [sum(marker in n.text and n.kind==kind for n in notes) for kind in ("answer","push")]
    seen.append(sum("件在等待"in n.text for n in notes))
    errors=[]
    if seen!=expected:errors.append("effect")
    if sum(marker in n.text for n in notes)!=sum(seen[:2]) or "must-not-leak"in str(notes):errors.append("leak")
    if session.work.mode!=("urgent"if filtered else "all"):errors.append("external control")
    if box.issues():errors.append("stuck")
    return dict(expected=expected,seen=seen,errors=errors,
                notes=[asdict(n)for n in notes] if errors else None)


def run(seed):
    rng=Random(seed)
    rows=[]
    for facts in product(("outside","completed","remaining"),(False,True),(False,True),(False,True),
                         ((),("push",),("read",),("read","push")),(False,True)):
        relation, fulfilled, soon, filtered, rights, ask = facts
        variants={}
        for shape,order in product(("canonical","mapped"),("forward","reverse")):
            try:
                r=trial(rng, relation, fulfilled, soon, filtered, rights, shape, order, ask)
            except Exception as exc:
                r=dict(errors=[type(exc).__name__,str(exc)[:130]],seen=None)
            variants[shape+"-"+order]=r
        equal=all(r["seen"]==variants["canonical-forward"]["seen"] for r in variants.values())
        rows.append(dict(condition=list(facts),passed=equal and all(not r["errors"] for r in variants.values()),
                         equal=equal,observed=variants))
    return rows


def main():
    p=argparse.ArgumentParser()
    p.add_argument("output",type=Path)
    p.add_argument("--seed")
    args=p.parse_args()
    assert __debug__ and sys.flags.isolated and sys.dont_write_bytecode
    assert replay.VERSION==version("agent-event-lab")=="0.4.0.dev40"
    assert Path(replay.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    seed=args.seed or token_hex(12)
    print("seed",seed,flush=True)
    script=sha256(Path(__file__).read_bytes()).hexdigest()
    rows=run(seed)
    with args.output.open("x",encoding="utf8",newline="\n")as out:
        json.dump(dict(script=script,seed=seed,rows=rows),out,ensure_ascii=False,allow_nan=False)
    print("equal",sum(r["equal"] for r in rows),"correct",sum(r["passed"]for r in rows),"of",len(rows))
    if not all(r["passed"]for r in rows):raise SystemExit(1)

if __name__=="__main__":main()
