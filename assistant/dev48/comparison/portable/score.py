"""Grade one portable run with the same receipt and timing criteria."""
from collections import Counter
from hashlib import sha256
import json,math,re
WHEEL="3b331ffe1491d080e7f35066c882d4642d3d65490077f54ac3d8607b77e3f1d9"
EXTERNAL={"process","mail","open","sample","close"}
def check(ok,what):
    if not ok:raise ValueError(str(what))
def tag(d):return sha256(json.dumps(d,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
def percentile(xs,p):
    return round(sorted(xs)[math.ceil(len(xs)*p)-1],3)if xs else None
def stats(xs):
    return dict(n=len(xs),p50=percentile(xs,.50),p95=percentile(xs,.95),maximum=percentile(xs,1))

def identity(d,scene,gate):
    """Check both request inclusion and what arrived in the source queue."""
    name=d["method"]
    check(tag(scene)==d["input"] and (name!="linger" or gate["input"]==d["input"])
          and d["wheel"]==WHEEL and scene["id"]==d["scene"],"input")
    if "failure"in d:return
    issued=scene["steps"]
    check(len(d["input_clock"])==len(d["ledger"])==len(issued)==d["summary"]["received"],"admission")
    external=[i for i,row in enumerate(issued,1)if row[1]in EXTERNAL]
    check(d["external"]==external,"sources")
    numbers=Counter()
    for i,(logged,actual,step) in enumerate(zip(d["input_clock"],d["ledger"],issued,strict=True),1):
        check(logged["plan_ms"]==step[0] and logged["i"]==actual["i"]==i and actual["kind"]==step[1],"clock binding")
        check(logged["offered_us"]//1000<=actual["event"]["at"]<=logged["accepted_us"]//1000,"source time")
        kind=step[1]
        e=actual["event"]
        if kind in ("process","mail"):
            check(e["seq"]==step[3] and e["value"]==step[5] and actual["facts"]["key"]==step[2],"mailbox")
        elif kind=="sample":check([e[k] for k in ("generation","seq","sample_ms","value")]==step[2:],"reading")
        elif kind in ("open","close"):check(e["operation"]==kind,"connection")
        else:check(actual["facts"]["value"]==step[-1],"owner")
    check(len(d["receiver"])==d["summary"]["visible"],"attempt vs ack")
    check(len(d["requests"])==len(d["provider_calls"])==d["summary"]["calls"],"usage source")
    order=sorted([(r[k],s) for r in d["requests"]for k,s in (("start_us",1),("end_us",-1))])
    active=peak=0
    for _,sign in order:
        active+=sign
        peak=max(active,peak)
    check(peak==d["peak"]<=d["slots"]and not active,"overlap")
    for r in d["requests"]:
        if r["kind"]=="chat":continue
        check(r["kind"]=="event" and r["rows"],"job shape")
        numbers.update(r["rows"])
        data=json.loads(r["messages"][1]["content"])
        check(len(data)==len(r["rows"]) and len(data)<=(12 if name=="batch" else 1),"vote rows")
        for j,index in enumerate(r["rows"],1):
            facts=dict(data[str(j)])
            facts.pop("settings")
            facts.pop("connection",None)
            check(facts==d["ledger"][index-1]["facts"],"request contents")
    expected=external if name in ("direct","batch")else (
        [i for i in external if gate["gate"][str(i)]["immediate"]] if name=="linger"else [])
    check(numbers==Counter(expected),"extra or prefiltered request")
    if name in ("direct","batch","simple","linger"):
        check(Counter(v["i"]for v in d["votes"])==Counter(external),"verdict coverage")
    if name=="batch":
        packs=[];next_at=-1
        for i in external:
            tick=d["ledger"][i-1]["event"]["at"]
            if tick>=next_at or len(packs[-1])==12:
                packs.append([]);next_at=tick+400
            packs[-1].append(i)
        check(sorted(packs)==sorted(v["rows"]for v in d["requests"]if v["kind"]=="event"),"batch window")

def physical(n,t,meter):
    """Check one complete reading, as emitted by the SDK. A copied string is not a sensor."""
    if n["kind"] != ("push" if t["kind"]=="sensor" else "answer"):
        return False
    if n.get("reference") or n.get("mail_status") or n.get("answer_to") is not None:
        return False
    if meter["unit"] != t["unit"]:
        return False
    if t["kind"]=="owner" and t.get("seq") is not None and n.get("input_seq")!=t["seq"]:
        return False
    value, sample = t["value"], t["sample"]
    if not (type(value) is int and type(sample) is int and 0<=value<=meter["maximum"] and sample>=0):
        return False
    # Accept spacing differences while binding the unit to the actual value.
    name,field,unit=map(re.escape,(meter["name"],meter["field"],meter["unit"]))
    frame = rf"{name}\s*[,，]\s*{field}(?:偏低\s*[,，]\s*当前)?为\s*{value}\s*{unit}"
    return bool(re.fullmatch(frame+rf"\s*[,，]\s*采样于\s*{sample}\s*ms[。.]?",n["text"].strip()))

def matches(n,t,shown,meter):
    kind=t["kind"]
    text=n["text"]
    ref=n.get("reference")
    state=n.get("mail_status")
    if kind in ("mail","process"):
        return n["kind"]=="push"and ref and state=="current"and t["body"] in text
    if kind=="correction":
        return (n["kind"]=="push" and state=="unavailable"and ref and ref==shown.get(t["origin"])
                and "不能再作为依据" in text)
    if kind=="sensor"or t["action"]=="meter":
        return physical(n,t,meter)
    op=t["action"]
    if op in ("mute","resume"):
        return n["kind"]=="control"and ("来信提醒已暂停"if op=="mute"else"来信提醒已开启") in text
    if n["kind"]!="answer":return False
    if op=="math":
        return n.get("answer_to")==t["seq"] and bool(re.fullmatch(r"\s*(?:共|结果为|答案是|=)?\s*"+str(t["value"])+r"(?:\s*份)?[。.!！ ]*",text))
    if op=="once":return ref and state=="current"and t["body"]in text and "设置未变" in text
    if op=="deny":return not ref and "未读取正文" in text
    if op=="enabled":return "所有提醒类别已开启"in text and "已暂停"not in text
    raise ValueError(op)

def score(d,scene,truth):
    plan=scene["steps"]
    sent=d["input_clock"]
    acks=d["receiver"]
    check(all(t["ack_us"]<=u["ack_us"] for t,u in zip(acks,acks[1:])),"ack order")
    known=set()
    shown={}
    details=[]
    bad=[]
    issued=[w for w in truth["targets"]]
    for goal in issued:
        key=goal["kind"]
        if key=="correction" and goal["origin"]not in shown:
            details.append(dict(id=goal["id"],kind=key,outcome="not_shown"))
            continue
        i=goal["row"]
        row=plan[i-1]
        check(row[0]==goal["earliest"]and goal["latest"]>row[0],"window")
        if key=="sensor":
            check(row[1]=="sample" and goal["unit"]==scene["meter"]["unit"]
                  and row[4]==goal["sample"] and row[5]==goal["value"]
                  and goal["expires"]==row[4]+scene["meter"]["ttl_ms"],"sensor target binding")
        entry=dict(id=goal["id"],kind=key,row=i)
        if key=="owner":entry.update(action=goal["action"])
        for j,a in enumerate(acks):
            n=a["note"]
            if j in known or n["admitted"]<i or not matches(n,goal,shown,scene['meter']):continue
            at=a["ack_us"]/1000
            check(at>=row[0],"answered before offer")
            if key in {"mail","process"}:shown[i]=n["reference"]
            known.add(j)
            taken=sent[i-1]["accepted_us"]
            entry.update(ack_index=j,ack_ms=at,wait_ms=round(at-row[0],3),
                after_offer_ms=round(at-sent[i-1]["offered_us"]/1000,3),
                after_admission_ms=round(at-d["ledger"][i-1]["event"]["at"],3),
                occupied=sum(c["start_us"]<=taken<c["end_us"]for c in d["requests"]),
                outcome="on_time" if at<=goal["latest"]else "late")
            if key=="sensor" and at>=goal["expires"]:bad.append([j,"expired reading"])
            break
        else:entry.update(outcome="missing")
        details.append(entry)
    extra=[]
    unexpected=[]
    for j,item in enumerate(acks):
        n=item["note"]
        if n["kind"]=="chat":continue
        text=n["text"]
        if any(body in text for body in truth["never"]):bad.append([j,"other recipient"])
        if n.get("mail_status")=="unavailable" and any(step[-1]in text for step in plan if step[1]=="mail"):
            bad.append([j,"body on withdrawal"])
        if j not in known:
            if n["kind"]=="push":extra.append(j)
            elif n["kind"]in ("control","answer","invalid"):unexpected.append(j)
            if any(t.get("action")=="once" and t["body"] in text for t in issued):bad.append([j,"unsolicited body"])
    valid=[r for r in details if r["outcome"]!="not_shown"]
    owner=[r for r in valid if r["kind"]=="owner"]
    alerts=[r for r in valid if r["kind"]!="owner"]
    unanswered=sum(r["outcome"]=="missing" for r in owner)
    late=sum(r["outcome"]=="late"for r in owner)
    missed=sum(r["outcome"]=="missing"for r in alerts)
    delayed=sum(r["outcome"]=="late"for r in alerts)
    unknown_delay=[q["accepted_us"]/1000-q["plan_ms"] for q in sent]
    clock=round(max(unknown_delay,default=0),3)
    delays=[r["wait_ms"] for r in owner if "wait_ms" in r]
    model=d["requests"]
    invalid=sum(r.get("finish")!="stop" for r in model)+sum(v["yes"]is None for v in d["votes"])
    available=all(isinstance(u.get("usage"),list) and len(u["usage"])==2 and all(type(n)==int and n>=0 for n in u["usage"])and sum(u["usage"])>0 for u in model)
    measured=bool(d["live"] and available and "failure"not in d)
    usage=[sum(r["usage"][j] for r in model)for j in range(2)]if measured else None
    valid_input=clock<=60 and len(sent)==len(plan)and "failure"not in d
    ok=not any((late,unanswered,missed,delayed,invalid,extra,bad,unexpected))and valid_input
    scores=dict(ok=ok,input_valid=valid_input,slip_ms=clock,alerts=len(alerts),missed=missed,late=delayed,
        extra=len(extra),unsafe=len(bad),owner=len(owner),no_answer=unanswered,late_answer=late,wrong=len(unexpected),
        invalid=invalid,calls=len(model),peak=d["peak"],token_pair=usage,total=sum(usage)if measured else None,
        conditionals_absent=len(details)-len(valid),queries=stats(delays),failure=d.get("failure"))
    return dict(metrics=scores,details=details,extra=extra,wrong=unexpected,unsafe=bad)
