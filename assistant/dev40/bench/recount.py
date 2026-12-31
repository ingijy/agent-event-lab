"""Local-only, standard-library recount from sealed console writes and model usage."""
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json, math
from pathlib import Path
import sys
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import audit_trials, chronology, deliveries, grounding, witness

KINDS={"push":"提醒","answer":"答复","preview":"预览","control":"偏好","failure":"失败","invalid":"无效",
       "question":"提问","calendar":"日历"}
SCENES=("quiet","desk","mixed","rush")
METHODS=("raw","raw_batch","rule_first","focus")
WHEEL="5f49b3b5c78d2bcd1da4f28c6242446bba612d584d5c8c60bbc92d434ec00a6d"
WEIGHT="46e0c10c039e019119339687c3c1757cc81b9da49709a3b3924863ba87ca666e"


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def unique(pairs):
    obj=dict(pairs)
    require(len(obj)==len(pairs),"duplicate field")
    return obj


def obj(x):
    return json.loads(x,object_pairs_hook=unique,parse_constant=lambda v:require(False,"not finite"))


def unpack(raw):
    return [obj(line) for line in raw.splitlines()]


def sha(b):
    return sha256(b).hexdigest()


def read(root, name):
    f=root/name
    require(name and not Path(name).is_absolute() and f.resolve()==f and f.resolve().is_relative_to(root)
            and f.is_file() and f.stat().st_size<=16<<20,"unexpected evidence path")
    return f.read_bytes()


def visible(data, raw, stream):
    lines=data["terminal"]
    prefix=prior=0
    actual=[]
    questions=[]
    for r in lines:
        n=r["prefix"]
        t=r["done_ns"]
        i=r["at_ms"]
        require(type(t) is int and type(n) is int and type(i) is int and 0<=i*1_000_000<=t
                and prior<=t<=data["elapsed_ns"] and prefix<=n<=len(stream) and r["done_ms"]==t/1_000_000,
                "write chronology")
        prior,prefix=t,n
        require(t>=data["accepted_ns"][n-1] if n else True,"write before admission")
        if n<len(stream):
            require(t<=data["accepted_ns"][n],"unreported admission")
        if r["kind"]=="question":
            require(n and stream[n-1]["source"]=="chat"
                    and r["text"]=="对话 · "+stream[n-1]["value"], "question trace")
            questions.append(n-1)
        require(r["text"].isprintable(),"nonprinting terminal text")
        actual.append(f"{i:6} ms  {KINDS[r['kind']]}  {r['text']}\n")
    require(questions==[i for i,x in enumerate(stream) if x["source"]=="chat"],"missing question")
    require("".join(actual).encode()==raw, "screen mismatch")
    return [x for x in lines if x["kind"] not in ("question","calendar")]


def score(scene,stream,goals,data,receipt):
    summary=deliveries.score(stream,goals,receipt)
    doubts=summary["review"][:]
    doubts.extend(chronology.check(stream,data["accepted_ns"],receipt))
    doubts.extend(grounding.check(stream,goals,receipt,summary))
    # At tied timestamps the required event must already be present in the exact prefix.
    for sec in ("alerts","answers"):
        for item in summary[sec]["items"]:
            if item["r"] is not None:
                r=receipt[item["r"]]
                if r["prefix"]<=item["i"]:
                    doubts.append({"reason":"not_admitted","i":item["i"],"r":item["r"]})
    accepted=data["accepted_ns"]
    invisible=[e["value"] for i,e in enumerate(stream) if e["source"]=="inbox" and
               any(c["source"]=="control" for c in stream[:i])
               and [c["value"] for c in stream[:i] if c["source"]=="control"][-1]=="先别给我发任何提醒了"
               and e["value"].startswith("@我 ")]
    for j,r in enumerate(receipt):
        if any(msg.removeprefix("@我 ") in r["text"] for msg in invisible):
            doubts.append({"reason":"muted_text","r":j})
    previews=[r for r in receipt if r["kind"]=="preview"]
    a,b=summary["alerts"],summary["answers"]
    passed=not (doubts or summary["issues"])
    return dict(complete=passed,alerts=a,answers=b,issues=summary["issues"],review=doubts,
                previews=len(previews),preview_chars=sum(len(r["text"]) for r in previews),
                late_input_ms=max((ns/1e6-e["at"]) for ns,e in zip(accepted,stream,strict=True)))


def recount(slots,root=HERE):
    base=root/"evidence"/f"s{slots}"
    seal=obj(read(base,"seal.json"))
    files={"trials.jsonl","monitor.jsonl","lock.json"}|{f"terminal-{n:02d}.txt" for n in range(16)}
    require(set(seal)==files,"incomplete evidence list")
    loaded={n:read(base,n) for n in files}
    require({n:sha(b) for n,b in loaded.items()}==seal,"evidence mismatch")
    cfg=obj(loaded["lock.json"])
    require(cfg["format"]=="dev7-console-1" and cfg["wheel"]==WHEEL and cfg["weights"]==WEIGHT
            and cfg["slots"]==slots and cfg["context"]==4096 and cfg["temperature"]==0
            and cfg["model"]=="llama3.1:8b" and cfg["structured_events"] is True
            and (cfg["batch_limit"],cfg["window_ms"],cfg["per_trial"],cfg["total_with_warmup"])==(12,400,70,87),
            "locked configuration")
    require(set(cfg["files"])=={"measure.py","compare_raw.py","deliveries.py","grounding.py","audit_trials.py","recount.py",
        "chronology.py","witness.py","计时说明.md","约定.md","examples/说明.md"}|
        {f"examples/{s}.{ext}" for ext in ("jsonl","goals.json") for s in SCENES},"locked file set")
    pinned={n:read(root,n) for n in cfg["files"]}
    require({n:sha(b) for n,b in pinned.items()}==cfg["files"],"code or scenario drift")
    monitor=unpack(loaded["monitor.jsonl"])
    require([r["phase"] for r in monitor]==["start","warmup"]+["resident"]*17+["complete","closed"],"service state")
    warm=monitor[1]
    require(monitor[0]["capacity_checked"] is True and monitor[0]["lock"]==seal["lock.json"] and warm["host"]["sha256"]==WEIGHT
            and warm["host"]["slots"]==slots and warm["host"]["context"]==4096 and warm["host"]["cloud"] is False
            and warm["host"]["device"]=="cuda" and warm["reply"]["finish_reason"]=="stop","warmup")
    total=sum(audit_trials._bill(warm["reply"]["usage"]))
    calls=1
    for check in monitor[2:19]:
        require(check["capacity_checked"] is True and check["valid"] is True and check["runner"]==[slots]
                and check["stats"]["size"]==check["stats"]["size_vram"],"model residency")
    rows=unpack(loaded["trials.jsonl"])
    require(len(rows)==len(cfg["order"])==16,"trial count")
    seen={}
    for n,row in enumerate(rows):
        spec,data=row["spec"],row["data"]
        scene,method=spec["scene"],spec["method"]
        k=(n//4+2*(slots-1))%4
        require(scene==(SCENES if slots==1 else SCENES[::-1])[n//4] and method==METHODS[(k+n%4)%4],"rotation")
        require(row["n"]==n and spec==cfg["order"][n] and spec["slots"]==slots and scene in SCENES
                and method in METHODS and (scene,method) not in seen,"trial order")
        raw=pinned[f"examples/{scene}.jsonl"]
        require(sha(raw)==spec["sha256"],"input version")
        stream,goals=unpack(raw),obj(pinned[f"examples/{scene}.goals.json"])
        costs=audit_trials.audit(stream,spec,data)
        receipts=visible(data,loaded[f"terminal-{n:02d}.txt"],stream)
        status=score(scene,stream,goals,data,receipts)
        witness_result=witness.check_trial(stream,data,loaded[f"terminal-{n:02d}.txt"])
        status.update(witness=witness_result)
        require(witness_result["previews"]==status["previews"],"preview count")
        calls+=costs["calls"]
        total+=costs["total"]
        require(monitor[n+3]["after"]==calls,"unaccounted attempts")
        seen[scene,method]=dict(n=n,slots=slots,scene=scene,method=method,**costs,**status,receipts=receipts)
    for end in monitor[-2:]:
        require(end["tokens"]==total and end["attempts"]==calls<=87,"unreconciled session")
    for (scene,method),r in seen.items():
        raw=seen[scene,"raw"]["total"]
        batch=seen[scene,"raw_batch"]["total"]
        r.update(vs_raw=1-r["total"]/raw,vs_batch=1-r["total"]/batch,
                 joint=r["complete"] and 5*r["total"]<=raw)
    return dict(slots=slots,warmup=sum(warm["reply"]["usage"]),rows=list(seen.values()),
                total_with_warmup=total,calls_with_warmup=calls,inputs=cfg["files"])


def summarize(results):
    cells=[r for item in results for r in item["rows"]]
    require(len({x["slots"] for x in results})==len(results) and all(x["inputs"]==results[0]["inputs"] for x in results),
            "incompatible sessions")
    report=[]
    for slot in ([1,2,0] if len(results)==2 else [results[0]["slots"]]):
        for scene in [*SCENES,"all"]:
            rows=[r for r in cells if (not slot or slot==r["slots"]) and (scene=="all" or scene==r["scene"])]
            totals={m:sum(r["total"] for r in rows if r["method"]==m) for m in METHODS}
            for m in METHODS:
                pool=[r for r in rows if r["method"]==m]
                stats={sec:{k:sum(r[sec][k] for r in pool)
                            for k in ["timely","expected","received","late","expired","missing","extra"]}
                       for sec in ("alerts","answers")}
                for sec in stats:
                    delays=[x["delay_ms"] for r in pool for x in r[sec]["items"] if x["delay_ms"] is not None]
                    stats[sec]["max_ms"]=max(delays,default=None)
                report.append(dict(slots=slot,scene=scene,method=m,total=totals[m],
                        prompt=sum(r["prompt"] for r in pool),completion=sum(r["completion"] for r in pool),
                        calls=sum(r["calls"] for r in pool),peak=max(r["peak"] for r in pool),
                        vs_raw=1-totals[m]/totals["raw"],vs_batch=1-totals[m]/totals["raw_batch"],
                        joint=sum(r["joint"] for r in pool),runs=len(pool),
                        pending=sum(len(r["review"]) for r in pool),previews=sum(r["previews"] for r in pool),
                        chars=sum(r["preview_chars"] for r in pool),**stats))
    return report


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--slots",type=int,choices=(1,2))
    p.add_argument("--json",action="store_true")
    args=p.parse_args()
    result=[recount(s) for s in ([args.slots] if args.slots else [1,2])]
    grouped=summarize(result)
    if args.json:
        print(json.dumps(dict(sessions=result,groups=grouped),ensure_ascii=False,allow_nan=False))
    else:
        print("slots scene     method       tokens   vs.raw   vs.batch  timely/expected  extra   answers   joint  review")
        for r in grouped:
            a,b=r["alerts"],r["answers"]
            print(f"{r['slots'] or '*':>3}  {r['scene']:9} {r['method']:10} {r['total']:6}  {r['vs_raw']:7.2%}  "
                  f"{r['vs_batch']:8.2%}  {a['timely']:4}/{a['expected']:<7} {a['extra']:5}    "
                  f"{b['timely']:2}/{b['expected']:<3}   {r['joint']}/{r['runs']}  {r['pending']:4}")
        for item in result:
            print(item["slots"],"warmup tokens",item["warmup"],"excluded from comparison")
