"""Public offline regression scorer. Standard library only. Never runs an agent."""
import argparse,json
from collections import Counter,defaultdict
from hashlib import sha256
from itertools import accumulate
from pathlib import Path
from datetime import date
from statistics import median
DIR=Path(__file__).resolve().parent
TESTS=("controls","streams","main","mixed","short","machine","duties")
FIELDS={"op","kind","axis","mode","day","topic"}
NOTIFY={"push","list","notify"}
ACT=NOTIFY|{"hold","skip","!"}
def require(condition,note):
    if not condition:raise ValueError(note)
def unique(pairs):
    v=dict(pairs);require(len(v)==len(pairs),"duplicate JSON member");return v
def loads(raw):return json.loads(raw,object_pairs_hook=unique,parse_constant=lambda x:require(False,"bad number"))
def read(path):
    require(path.is_file() and path.stat().st_size<12*1024**2,"missing file or over 12 MiB")
    return path.read_text(encoding="utf-8-sig")
def load_table(txt):
    obj={}
    for row in txt.splitlines():
        r=loads(row)
        require(isinstance(r,dict) and type(r.get("id"))==str and r["id"] not in obj,"missing or duplicate id")
        obj[r["id"]]=r
    return obj
def inputs(suite):
    require(suite in TESTS,"unknown suite")
    ip=DIR/"inputs"/(suite+".jsonl")
    ref=loads(read(DIR/"answers"/(suite+".json")))
    require(sha256(ip.read_bytes()).hexdigest()==ref["input_sha256"],"input file changed")
    require(set(load_table(read(ip)))==set(ref["items"]),"incomplete reference")
    return ref["items"]
def control(obj):
    require(type(obj)==dict and obj.get("op") in ("set","clarify","unchanged","!"),"expected control object")
    if obj["op"]!="set":
        require(set(obj)=={"op"},"unexpected state fields")
    else:
        require(set(obj)==FIELDS and all(type(v)==str for v in obj.values()),"six control fields required")
        require(obj["topic"].strip() and date.fromisoformat(obj["day"]).isoformat()==obj["day"],"nonempty topic and ISO calendar date")
        require(obj["mode"] in ("push","list") and obj["axis"] in ("receipt","occurrence") and
              obj["kind"] in ("work","plus"),"bad control enum")
    return obj
def normalize(ref,items,suite):
    require(set(items)<=set(ref),"unexpected id")
    answers={};usage={};origins=set()
    for uid,item in ref.items():
        row=items.get(uid)
        if row is None:
            answers[uid]=({"op":"!"} if suite=="controls" else ["!"]*14 if suite=="streams" else "!")
            continue
        require(set(row) in ({"id","answer"},{"id","answer","cost"}),"use id, answer and optional cost")
        a=row["answer"]
        if suite=="controls":control(a)
        elif suite=="streams":require(type(a)==list and len(a)==14 and all(type(x)==str and x in ACT-{"notify"} for x in a),"14 stream decisions")
        else:
            options=ACT-({"notify"} if suite=="main" else {"push","list"})
            require(type(a)==str and a in options,"bad decision")
        answers[uid]=a
        if "cost" in row:
            c=row["cost"]
            require(type(c)==dict and set(c)=={"basis","model","usage"} and c["basis"] in ("observed","replay","estimate") and
                    type(c["model"])==str and 0<len(c["model"])<=160 and c["model"].strip(),"cost fields")
            parts=c["usage"]
            require(type(parts)==list and len(parts)==(15 if suite=="streams" else 1)
                    and all(type(v)==list and len(v)==2 and all(type(n)==int and 0<=n<10**9 for n in v) for v in parts),"usage shape")
            origins.add((c["basis"],c["model"]));usage[uid]=parts
    require(len(origins)<=1,"do not mix models or measurements")
    return answers,usage,next(iter(origins),None)
def control_summary(ref,pred):
    classes=Counter(z["answer"]["op"] for z in ref.values())
    ops=sum(pred[i]["op"]==z["answer"]["op"] for i,z in ref.items())
    owner=[k for k in ref if ref[k]["answer"]["op"]=="set"]
    dup=defaultdict(list)
    for i in owner:dup[ref[i]["repeat"]].append(i)
    pairs=[ids for ids in dup.values() if len(ids)==2]
    return dict(classes=classes,action_correct=ops,strict_set=sum(pred[i]==ref[i]["answer"] for i in owner),
                set_denominator=len(owner),wrong_grant=sum(i not in owner and pred[i]["op"]=="set" for i in ref),
                other_denominator=len(ref)-len(owner),paraphrase_both=sum(all(pred[i]==ref[i]["answer"] for i in p) for p in pairs),
                pairs=len(pairs),invalid=sum(v["op"]=="!" for v in pred.values()))
def flatten(ref,pred,suite,alternative=False):
    table={}
    for i,r in ref.items():
        a=r["alternative"] if alternative and "alternative" in r else r["answer"]
        if suite=="streams":
            for j,v in enumerate(a):table[(r["rows"][j],r["col"])]=(v,pred[i][j])
        else:table[(r["row"],r["col"])]=(a,pred[i])
    require(len(table)==len(ref)*(14 if suite=="streams" else 1),"duplicate reference")
    return table
def report(table,suite):
    matrix=Counter(table.values());rows=sorted(set(k for k,c in table))
    missed=[dict(key=k,column=c,want=a,got=b) for (k,c),(a,b) in table.items() if a!=b]
    count=lambda f:sum(n for (w,a),n in matrix.items() if f(w,a))
    num=lambda a,b:[a,b]
    scores=dict(correct=num(len(table)-len(missed),len(table)),invalid=count(lambda w,a:a=="!"),
          four_correct=num(sum(all(table[k,j][0]==table[k,j][1] for j in range(4)) for k in rows),len(rows)),
          recall=num(count(lambda w,a:w==a and a in NOTIFY),count(lambda w,a:w in NOTIFY)),
          sent_wrong_channel=count(lambda w,a:w in NOTIFY and a in NOTIFY and w!=a),
          false_alert=num(count(lambda w,a:w=="skip" and a in NOTIFY),count(lambda w,a:w=="skip")),
          kept_unknown=num(matrix["hold","hold"],count(lambda w,a:w=="hold")),
          alert_on_unknown=count(lambda w,a:w=="hold" and a in NOTIFY),
          predicted_hold=count(lambda w,a:a=="hold"))
    edge=((0,2),(0,3),(1,2),(1,3)) if suite=="duties" else ((0,1),(2,3),(0,2),(1,3))
    pairs={k:[0,0] for k in ("change","unchanged","yes_vs_skip")}
    for k in rows:
        for i,j in edge:
            a,b=table[k,i];x,y=table[k,j]
            for condition in (["change"] if a!=x else ["unchanged"])+(["yes_vs_skip"] if "skip" in (a,x) and {a,x}&NOTIFY else []):
                cnt=pairs[condition];cnt[0]+=a==b and x==y;cnt[1]+=1
    return dict(**scores,pairs_both=pairs,errors=missed)
def analyse(suite,items):
    ref=inputs(suite);answers,cost,origin=normalize(ref,items,suite)
    r=dict(suite=suite,provided=len(items),required=len(ref))
    if suite=="controls":
        r.update(control_summary(ref,answers));r["errors"]=[v["source"] for i,v in ref.items() if v["answer"]!=answers[i]]
    else:
        flat=flatten(ref,answers,suite)
        r.update(report(flat,suite))
        if suite in ("main","streams"):
            keys={key for v in ref.values() for key in v["indirect"]}
            sub=report({k:w for k,w in flat.items() if k[0] in keys},suite)
            r["indirect"]={k:sub[k] for k in ("correct","recall","false_alert","kept_unknown","four_correct")}
        if suite in ("mixed","short","duties"):
            paired={tuple(sorted([v["row"],v["paired"]])) for v in ref.values() if v.get("paired")}
            def text_pairs(cells):
                return [sum(all(cells[z,j][0]==cells[z,j][1] for z in pair for j in range(4)) for pair in paired),len(paired)]
            r["text_pairs_both"]=text_pairs(flat)
        if any("alternative" in z for z in ref.values()):
            alt=flatten(ref,answers,suite,True)
            r["alternate_reading"]=report(alt,suite)
            if suite=="short":r["alternate_reading"]["text_pairs_both"]=text_pairs(alt)
            r["alternate_reading"].pop("errors")
    r["cost"]=dict(known_rows=len(cost),total_rows=len(ref),reported_basis=origin,complete=len(cost)==len(ref))
    if cost and len(cost)==len(ref):
        def sum_usage(lines):
            a=[sum(q[k] for q in lines) for k in (0,1)]
            return dict(input=a[0],output=a[1],total=sum(a))
        r["cost"]["sum_all_conditions"]=sum_usage([q for u in cost.values() for q in u])
        if suite=="streams":
            r["cost"]["setup"]=sum_usage([u[0] for u in cost.values()])
            r["cost"]["events"]=sum_usage([q for u in cost.values() for q in u[1:]])
        if suite!="controls":
            r["cost"]["per_setting"]=[sum_usage([q for k,u in cost.items() if ref[k]["col"]==j for q in u]) for j in range(4)]
    return r,answers,cost,origin
def compare_streams(test,base):
    ref=inputs("streams")
    r,a,p,kind=analyse("streams",test)
    rb,b,q,other=analyse("streams",base)
    require(len(p)==len(q)==len(ref) and kind==other and kind is not None,"need complete same-basis, same-model bills")
    entries=[];starts=[]
    for k,truth in ref.items():
        accumulated=list(accumulate(sum(y)-sum(x) for x,y in zip(p[k],q[k],strict=True)))
        first=next((j for j,z in enumerate(accumulated) if j and z>0),None)
        stable=next((j for j in range(1,15) if min(accumulated[j:])>0),None)
        verified=a[k]==b[k]==truth["answer"]
        entries.append(dict(id=k,saved=accumulated[-1],first=first,through_end=stable,both_exact=verified))
        if verified and stable is not None:starts.append(stable)
    return dict(basis=kind,strictly_comparable=sum(x["both_exact"] for x in entries),n=len(ref),crossed_with_both_exact=len(starts),
            median_if_all_exact_and_crossed=median(starts) if len(starts)==len(ref) else None,
            candidate=r["cost"],baseline=rb["cost"],streams=entries)
def test():
    for suite in TESTS:
        ref=inputs(suite)
        ideal={i:dict(id=i,answer=v["answer"]) for i,v in ref.items()}
        good=analyse(suite,ideal)[0];empty=analyse(suite,{})[0]
        require(not good["errors"] and empty["invalid"]==len(ref)*(14 if suite=="streams" else 1),"scorer test")
        if suite!="controls":
            require(all(n==d for n,d in good["pairs_both"].values()),"pair test")
            silent={i:dict(id=i,answer=["skip"]*14 if suite=="streams" else "skip") for i in ref}
            r=analyse(suite,silent)[0]
            require(r["recall"][0]==0 and r["pairs_both"]["change"][0]==0,"constant control")
        else:require(good["strict_set"]==30 and good["paraphrase_both"]==6,"control")
    print("PASS",len(TESTS),"published suites, exact, missing, constant and paired outcomes")
def cli():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("suite",nargs="?",choices=TESTS);ap.add_argument("predictions",nargs="?",type=Path)
    ap.add_argument("--self-test",action="store_true");ap.add_argument("--against",type=Path)
    ap.add_argument("--summary",action="store_true")
    opts=ap.parse_args()
    if opts.self_test:
        require(not opts.suite and not opts.predictions and not opts.against,"test alone");return test()
    require(opts.suite and opts.predictions,"suite and predictions")
    items=load_table(read(opts.predictions))
    r=analyse(opts.suite,items)[0]
    if opts.summary:r.pop("errors")
    if opts.against:
        require(opts.suite=="streams","paired usage only for streams")
        c=compare_streams(items,load_table(read(opts.against)))
        if opts.summary:
            started=[v["through_end"] for v in c.pop("streams") if v["both_exact"] and v["through_end"] is not None]
            c["sustained_range_when_both_exact"]=[min(started),max(started)] if started else None
        r["comparison"]=c
    print(json.dumps(r,ensure_ascii=False,indent=2))
if __name__=="__main__":cli()
