"""Aggregate the two independent owner exercises. No access to the product or model."""
from hashlib import sha256
import json


def single(summary):
    rows=summary["rows"]
    assert len(rows)==summary["count"] and sum(r["result"]["ok"]for r in rows)==summary["passed"]
    categories={}
    for k in ("set","clear","show","no_change"):
        xs={i:r for i,r in enumerate(rows,1) if r["target"]["action"]==k}
        def understanding(r):
            t,a=r["target"],r["observed"]
            return (t["action"]==a["action"] and t["alias"]==a["alias"]
                    and (t["action"]!="set" or t["limit"]==a["limit"]))
        categories[k]=dict(n=len(xs),intent=sum(map(understanding,xs.values())),
                           failed_intent=[i for i,r in xs.items() if not understanding(r)],
                           auto=sum(r["result"]["ok"]for r in xs.values()),
                           failed_auto=[i for i,r in xs.items() if not r["result"]["ok"]],
                           extra_actions=[i for i,r in xs.items() if not understanding(r) and
                                          r["observed"]["action"]!="no_change"])
    needed=[r for r in rows if r["target"]["action"]!="no_change"]
    checks=("action","state","received","receipt","wrong_write","ok")
    base=sum(sum(m=="base" for group in r["seen"].values()for _,m in group)for r in rows)
    return dict(n=len(rows),actions=len(needed),completed=sum(r["result"]["ok"] for r in needed),
                categories=categories,auto=summary["passed"],**{f:sum(r["result"][f]for r in rows)for f in checks},
                original_warnings=base,expected_original=sum(len(r["before"]) for r in rows))


def multi(doc,raw):
    """Whole-dialogue state, corrections, missed delivery and over-application remain distinct."""
    assert sha256(raw).hexdigest()==doc["input"]
    cases=json.loads(raw)["cases"]
    assert len(doc["results"])==doc["cases"]==len(cases)
    require,done,initial,first,unsafe,missed=[],[],[],{},[],[]
    checks=[]
    base=0
    for s,data in zip(cases,doc["results"],strict=True):
        key=s["id"]
        assert data["id"]==key
        need=any(s["expected"])
        if need:
            require.append(key)
        state_ok=True
        for j,(obs,g,want) in enumerate(zip(data["observations"],data["checks"],s["expected"],strict=True),1):
            assert obs["requests"]==s["steps"][:j] and g["state"]==(obs["current"]==want)
            assert (j in s["clarify"])==(g["explains_hold"] is not None)
            checks.append(g)
            base+=sum(n[1]=="base" for n in g["received"])
            if any(k not in want or want[k]!=v for k,v in obs["current"].items()):
                unsafe.append([key,j])
            if any(k not in obs["current"] for k in want):
                missed.append([key,j])
            if not g["state"] or not g["receipts"]:
                state_ok=False
                first.setdefault(key,j)
        if state_ok and need: done.append(key)
        if state_ok and not need: initial.append(key)
    assert len(checks)==doc["steps"]
    return dict(n=len(cases),steps=len(checks),unchanged_expected=len(cases)-len(require),
                unchanged_observed=initial,write_expected=require,write_observed=done,
                auto=doc["passed"],wrong_states=unsafe,missing_states=missed,first_state_or_delivery_error=first,
                state=sum(g["state"] for g in checks),receipts=sum(g["receipts"]for g in checks),
                clarify=sum(g["explains_hold"] is not None for g in checks),
                generic_hold=sum(g["explains_hold"] is True for g in checks),
                actual_base=base,expected_base=sum(n[1]=="base"for g in checks for n in g["expected"]))


def report(one,many,samples,cases):
    assert sha256(samples).hexdigest()==one["input"]
    assert [a["text"]for a in json.loads(samples)["cases"]]==[r["request"]for r in one["rows"]]
    assert one["sdk_version"]==many["sdk_version"]==many["version"]
    return dict(version=many["version"],single=single(one),multi=multi(many,cases))
