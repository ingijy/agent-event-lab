"""Replay each installed comparison against captured first responses.
No inference service is used. Requires Python 3.10+ with the release installed.
"""
from collections import Counter
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
import json, runpy, sys

HERE=Path(__file__).resolve().parent
PINS={"client.py":"efa663a4e56913dd1cc1f41422fb43ecb2bbfe0731d4177b49c3961b709e7ced","manual.py":"9ad450642e3ace2ac3ae86e8727cb0fc34c6a3658c59a5b279cd070433d8fa07","manual_known.py":"fd099dfcaf3852ef7dcfe81f427aa7454da095050d8b66abe27eaa37fec99544","judge.py":"8d06c6e4c2e1602e03ad8abd8b69b30a938c729ce889b5cf6f2dfad0b3e336ee","observe.py":"533baeeb319d32335fb69444600aa12ad91ee1e5895366030de9451baac51bcb"}
DATA="83d54192f15359eef0f6fab4611dad4c9d31d95d4926fc75755947a7877ab8c5"
PROVIDERS=("previous","local","live8","live3")
LABELS=[(v,p) for v in PROVIDERS[1:] for p in (("none","careful") if v=="local" else ("none","careful","copy"))]
PORTS=("notify","refresh")


def check(good,msg):
    if not good:
        raise ValueError(msg)

def sha(p):
    check(p.resolve()==p and p.is_file(),"file")
    return sha256(p.read_bytes()).hexdigest()

def fetch(p,digest=None):
    if digest is not None:
        check(sha(p)==digest,p.name)
    return json.loads(p.read_bytes())

def tools():
    check(sys.flags.isolated and sys.flags.dont_write_bytecode and __debug__,"Use -I -B -X utf8")
    check(all(sha(HERE/n)==h for n,h in PINS.items()),"helpers")
    return tuple(runpy.run_path(str(HERE/n)) for n in ("client.py","judge.py","observe.py"))

def dataset(source):
    check(sha(source)==DATA,"captured data required")
    grade=tools()[1]
    records=list(grade["items"](source,labels=True))
    check(len(records)==24 and Counter(v for *_,v in records)==Counter({
        "<":3,"<=":3,"==":3,"!=":3,">=":3,">":3,None:6}),"distribution")
    return records

def firsts(edition,records):
    here=HERE/"responses"
    items={}
    for mode in (("previous",) if edition==49 else PROVIDERS[1:]):
        folder=here/mode
        last=fetch(folder/"complete.json")
        begin=fetch(folder/"begin.json",last["begin"])
        check(begin["mode"]==mode and begin["edition"]==edition and begin["inputs"]==DATA,"context")
        check(len(last["files"])==len(records),"count")
        vals={}
        for k,ctx,text,expected in records:
            data=fetch(folder/(k+".json"),last["files"][k])
            check(data["request"]=="对照 site "+text,"question")
            check(len(data["calls"])==data["consumed"]<=int(mode.startswith("live")),"call cap")
            vals[k]=data
        if mode.startswith("live"):
            check(last["requests"]==1+sum(t["consumed"] for t in vals.values()),"whole cost")
            check(last["runner_stopped"] and last["no_retry"],"end of run")
            check(sha(folder/"charges.jsonl")==last["charges"] and sha(folder/"warm.json")==last["warm"],"billing")
            charges=[json.loads(x)for x in (folder/"charges.jsonl").read_bytes().splitlines()]
            check(len(charges)==2*last["requests"],"bill count")
            start={x["number"]:x["arm"] for x in charges if "start" in x}
            final={x["number"]:x for x in charges if "usage" in x}
            check(sorted(start)==sorted(final)==list(range(1,last["requests"]+1)),"pair")
            check(Counter(start.values())==Counter(["warm"]+[k for k,o in vals.items() if o["calls"]]),"bill identity")
            for i,o in final.items():
                key=start[i]
                resp=fetch(folder/"warm.json")["reply"] if key=="warm" else vals[key]["calls"][0].get("answer")
                check(key==o["arm"] and (resp or {}).get("usage")==o["usage"],"usage")
        else:
            check(last["requests"]==0,"offline")
        items[mode]=vals
    return items

def summary(facts):
    s=Counter()
    problems={}
    for k,entry in facts.items():
        change=entry["want"] is not None
        t=entry["out"]
        s["change" if change else "leave"]+=1
        if t["ok"]: s["done" if change else "respected"]+=1
        else: problems[k]=t["score"]["problems"][:1]
        s["incorrect_enabled"]+=int(t["selected"] is not None and t["selected"]!=entry["want"])
        s["extra_turns"]+=int(t["command"] is not None)
        s["other_failed"]+=int(not t["other"])
        s["readback_ok"]+=int(t["correct"])
        s["changed_first"]+=int(not t["visible"])
        s["unexpected_calls"]+=t["extra_calls"]
        s["failed_stop"]+=int(bool(t["off"]) and not t["off"]["ok"])
        s.update(t["score"]["count"])
    return {"counts":dict(s),"errors":problems}

def generate(edition,source):
    client,judge,case=tools()
    check(version("agent-event-lab")=="0.4.0.dev"+str(edition),"installed edition")
    records=dataset(source)
    inputs=firsts(edition,records)
    for variant,person in ([("manual","fixed")] if edition==49 else [("manual","fixed"),("known","fixed")]+LABELS):
        for via in PORTS:
            log={}
            for key,ctx,text,want in records:
                manual=variant in ("manual","known")
                if manual and want is None: continue
                captured=None if manual else inputs[variant][key]
                trial=case["replay"](ctx,text,captured,variant,person,via,want)
                log[key]=dict(want=want,out=trial)
            yield variant+"-"+person+"-"+via,log,summary(log)

def perception(edition,source):
    api,judge,_=tools()
    records=dataset(source)
    data=firsts(edition,records)
    report={}
    for name,items in data.items():
        issues={}
        hits=Counter()
        times=[]
        for k,ctx,txt,want in records:
            r=items[k]
            p=judge["classify"](ctx,want,r)
            hits["change" if want else "leave"]+=1
            for tag in ("complete","helpful","misleading","changed","menu"):
                hits[tag]+=int(p[tag])
            hits["advice_on_ask"]+=int(want is None and p["draft"] is not None)
            hits["unanswered"]+=r["unanswered"]
            hits["no_write"]+=int(not r["writes"])
            hits["requests"]+=r["consumed"]
            hits["input"]+=r["usage"]["known_input"]
            hits["output"]+=r["usage"]["known_output"]
            hits["unknown"]+=r["usage"]["unknown"]
            if r["first_us"] is not None: times.append(r["first_us"])
            issues[k]=p
        report[name]=dict(counts=dict(hits),first_us=sorted(times),cases=issues)
    return report

def main():
    ed=50
    source=HERE/"rules.json"
    root=HERE/"out"/str(ed)
    pinned=fetch(root/"report.json")
    check(perception(ed,source)==pinned["first"],"first")
    modes={}
    for key,log,results in generate(ed,source):
        original=fetch(root/(key+".json"),pinned["files"][key])
        check(log==original and pinned["outcomes"][key]==results,key)
        modes[key]=results["counts"]
    check(set(modes)==set(pinned["files"]),"set")
    for key,m in modes.items():
        print(key,m.get("done",0),"/",m["change"],"extra turns",m["extra_turns"])
    print("Recorded answers replayed. A human choice here is simulated.")

if __name__=="__main__":
    main()
