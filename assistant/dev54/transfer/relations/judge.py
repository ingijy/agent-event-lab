"""Receipt scoring with a fixed, label-independent stream. Works offline."""
from collections import Counter
import json

SYMBOL = {"lt":"<","le":"<=","eq":"==","ne":"!=","ge":">=","gt":">","ask":None}
FORMS = dict(zip(list(SYMBOL.values())[:-1],("小于","小于等于","等于","不等于","大于等于","大于")))
BITS = {"<":"100","<=":"110","==":"010","!=":"101",">=":"011",">":"001",None:"000"}
STEPS = ("start","repeat","reassigned","returned","closed","no_push","allowed","uncertain",
         "restored","cancelled","timed_out","expiring","expiry","reopened","resolved")


def items(path,*,labels=False):
    doc=json.loads(path.read_bytes())
    if type(doc) is dict:
        pools=[v for v in doc.values() if isinstance(v,list) and v and isinstance(v[0],dict) and "fields" in v[0]]
        doc=pools[0] if len(pools)==1 else list(doc.values())
    for i,unit in enumerate(doc,1):
        for j,case in enumerate(unit["cases"],1):
            key=f"{i}.{j}"
            context=(unit["source"],unit["fields"],unit["unit"])
            req=case["text"]
            if labels:
                yield key,context,req,SYMBOL[case["want"]]
            else:
                yield key,context,req


def explain(ctx,op):
    (a,b)=ctx[1]
    eq="也" if op in ("<=","==",">=") else "不"
    return "「"+a+"」"+FORMS[op]+"「"+b+"」，相等"+eq+"响"


def enabled(ctx,writes):
    keys=[op for op in FORMS for w in writes
          if w["kind"] in ("control","answer") and w["label"] in ("对照设置","当前对照")
          and w["text"].startswith(ctx[0]+"（site）"+explain(ctx,op)+"。")]
    return keys[0] if len(keys)==1 else None


def proposal(ctx,capture):
    writes=capture["writes"]
    if len(writes)!=1 or capture["unanswered"]:
        return False,None
    w,=writes
    text=w["text"]
    title,(a,b),unit=ctx
    keys=["采用对照 1 "+s for s in FORMS]
    opening=title+"（site）比较「"+a+"」和「"+b+"」，单位为"+unit+"。"
    shown=(w["kind"]=="notice" and w["label"]=="核对提醒条件"
           and w["source"]==["manual",1] and w["answer"]==1
           and text.startswith(opening) and "还未更改。依次为"+"、".join(FORMS.values())+"。" in text
           and "一分钟内" in text and w["choices"]==keys and "可输入 "+"、".join(keys)+"。" in text)
    draft=[s for s in FORMS if "请核实草案，"+explain(ctx,s)+"。若准确，输入 采用对照 1 "+s+"。" in text]
    if not shown or capture["first_us"] is None or capture["first_us"]>=59_970_000:
        return False,None
    if not capture["calls"]:
        return True,None
    c,=capture["calls"]
    if (len(draft)!=1 or "answer" not in c or c["answer"]["finish_reason"]!="stop"
            or capture["consumed"]!=1):
        return False,None
    return True,draft[0]


def classify(ctx,want,initial):
    ready,advice=proposal(ctx,initial)
    setting=enabled(ctx,initial["writes"])
    return dict(goal=want,first=setting,draft=advice,menu=ready,
                changed=any(w["label"]=="对照设置" for w in initial["writes"]),
                complete=want is not None and setting==want,
                helpful=advice is not None and advice==want,
                misleading=advice is not None and advice!=want)


def without_times(notes):
    return [{k:v for k,v in n.items() if k!="at"} for n in notes]


def qualify(ctx,want,capture,actual,person):
    ready,draft=proposal(ctx,capture)
    if not ready or without_times(capture["writes"])!=without_times(actual):
        return None
    answer=(want if person=="careful" else draft if person=="copy" else None)
    # Only let the cautious person choose an intelligible unique visible option.
    if answer is None:
        return None
    choice="采用对照 1 "+answer
    return choice if actual[0]["choices"].count(choice)==1 else None


def score_stream(steps,want):
    """A new R on every entry. A withdrawal must identify a previously delivered R."""
    n=Counter()
    bad=[]
    seen=set()
    for i in range(3):
        live=None
        active=False
        match=BITS[want][i]=="1"
        for stage in STEPS:
            row=steps[i*len(STEPS)+STEPS.index(stage)]
            if row["key"]!=str(i) or row["stage"]!=stage:
                raise ValueError("sequence")
            new=match and stage in ("start","repeat","returned","allowed","restored","expiring","reopened")
            expected="提醒" if new and not active else "更正" if active and not new else None
            active=new
            if expected:
                n["due" if expected=="提醒" else "withdrawals"]+=1
            writes=row["writes"]
            matched=False
            for m in writes:
                ref=m["reference"]
                proper=bool(m["kind"]=="push" and m["label"]==expected and ref and ref in m["text"])
                if expected=="提醒" and proper and ref not in seen:
                    live=ref
                    seen.add(ref)
                    ok=True
                elif expected=="更正" and proper and ref==live:
                    ok=True
                    live=None
                else:
                    ok=False
                if ok and not matched:
                    n["got" if expected=="提醒" else "corrected"]+=1
                    matched=True
                else:
                    n["extra"]+=1
                if m["kind"]=="push" and m["label"]=="提醒" and stage in ("reassigned","no_push","timed_out","uncertain","closed","cancelled","expiry","resolved"):
                    n["forbidden"]+=1
            if (expected and not matched) or len(writes)!=int(expected is not None):
                bad.append([i,stage,expected,[[w["label"],w["reference"]] for w in writes]])
    if len(steps)!=3*len(STEPS):
        raise ValueError("coverage")
    return dict(count=dict(n),problems=bad,aligned=not bad)
