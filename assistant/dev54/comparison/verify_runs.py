"""Offline audit of the installed release. Reads synthetic first receipts, never starts a provider."""
from collections import Counter
from hashlib import sha256
import argparse
import json
import math
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
VERSION = "0.4.0.dev54"
WHEEL = "9f881811459fbc813ec2a7527e35fd69fd5c8ddec45d0582dc61d999e771efb3"
INDEX = "aa0f1b35ff6bb64f6990334043a40a6d7bd3c744657360eb213b39f679ba7c6b"

def require(test, why):
    if not test:
        raise ValueError(why)

def data(path, digest):
    require(path.resolve() == path and path.is_file(), path.name)
    body = path.read_bytes()
    require(sha256(body).hexdigest() == digest, "different file " + path.name)
    return body

def summary(rows):
    out = dict(runs=len(rows), passed=sum(r["pass"] for r in rows),
               comparable=sum(r["timing"] for r in rows), tokens=None)
    for key in ("signals","event_calls","chat_calls","calls","alerts","missed","late",
                "extra","owner","no_answer","late_answer","wrong","invalid","unsafe",
                "pushes","during","during_on_time","math","math_on_time"):
        out[key] = sum(row[key] for row in rows)
    out["peak"] = max(r["peak"] for r in rows)
    out["extra_per_push"] = out["extra"]/out["pushes"] if out["pushes"] else None
    for key in ("notification", "foreground", "question"):
        waits = sorted(t for r in rows for t in r[key])
        out[key] = dict(n=len(waits), p95=waits[math.ceil(.95*len(waits))-1] if waits else None,
                        maximum=max(waits, default=None))
    return out

def verify():
    require(sys.flags.isolated and sys.dont_write_bytecode and __debug__, "use -I -B")
    dest=HERE/"offline"
    index=json.loads(data(dest/"index.json",INDEX))
    require(index["version"] == VERSION and index["wheel"] == WHEEL and
            index["kind"] == "offline" and index["provider"] == "scripted" and
            index["measured_tokens"] is None, "release or run kind")
    data(HERE.parent/("agent_event_lab-"+VERSION+"-py3-none-any.whl"),WHEEL)
    for name,digest in index["anchors"].items():
        require((HERE/name).resolve().is_relative_to(HERE), "input path")
        data(HERE/name,digest)
    jobs=runpy.run_path(str(HERE/"joint.py"))
    audit=runpy.run_path(str(HERE/"B/audit.py"))["audit"]
    grader=runpy.run_path(str(HERE/"portable/score.py"))
    cases=index["cases"]
    routes=index["order"]
    require(len(cases)==8 and set(cases)==set(jobs["BUNDLE"]) and
            len(routes)==6 and routes==list(jobs["METHODS"]), "suite")
    runs={}
    for cap in (1,2):
        for key in cases:
            source,answer=jobs["BUNDLE"][key]
            scene,target=[json.loads(data(HERE/n,index["anchors"][n])) for n in (source,answer)]
            for method in (routes if cap==1 else list(reversed(routes))):
                label=f"{cap}-{key}-{method}"
                item=index["runs"][label]
                d=json.loads(data(dest/(label+".json"),item["sha"]))
                require((d["wheel"],d["live"],d["slots"],d["method"])==(WHEEL,False,cap,method)
                        and (item["slots"],item["method"],item["case"])==(cap,method,key),label)
                # Resolve the exact row, permission and acknowledgement for every target.
                result=jobs["grade"](d,scene,target,grader,audit)
                a=result["audit"]
                metrics=result["metrics"]
                require(a["ok"]==item["ok"] and a["errors"]==item["errors"]
                        and item["metrics"]==metrics and metrics["total"] is None
                        and metrics["token_pair"] is None and metrics["peak"]<=cap
                        and item["calls"]==len(d["requests"]) and item["external"]==d["external"], label)
                event=[r["rows"] for r in d["requests"] if r["kind"]=="event"]
                chat=sum(r["kind"]=="chat" for r in d["requests"])
                if method=="direct":
                    require(all(len(x)==1 for x in event) and
                            Counter(x[0] for x in event)==Counter(d["external"]), "direct coverage")
                require(chat+len(event)==metrics["calls"], "request count")
                group=dict(case=key,slots=cap,method=method,signals=len(d["external"]),
                           event_calls=len(event),chat_calls=chat,
                           pushes=sum(x["note"]["kind"]=="push" for x in d["receiver"]),
                           timing=a["same_speed"] and a["clock_ok"] and metrics["input_valid"],
                           notification=[],foreground=[],question=[],during=0,
                           during_on_time=0,math=0,math_on_time=0,
                           errors=a["errors"],unmatched=result["extra"],**metrics)
                for t in result["details"]:
                    if t["outcome"]=="not_shown":
                        continue
                    owner=t["kind"]=="owner"
                    if "wait_ms" in t:
                        group["foreground" if owner else "notification"].append(t["wait_ms"])
                    if owner:
                        at=d["input_clock"][t["row"]-1]["accepted_us"]
                        busy=any(z["start_us"]<=at<z["end_us"] for z in d["requests"])
                        group["during"]+=int(busy)
                        group["during_on_time"]+=int(busy and t["outcome"]=="on_time")
                        if t.get("action")=="math":
                            group["math"]+=1
                            group["math_on_time"]+=int(t["outcome"]=="on_time")
                            if "wait_ms" in t:
                                group["question"].append(t["wait_ms"])
                group["pass"]=a["ok"] and metrics["ok"]
                runs[label]=group
    require(set(runs)==set(index["runs"]) and len(runs)==96, "run coverage")
    table={str(n):{m:summary([runs[f"{n}-{k}-{m}"] for k in cases]) for m in routes} for n in (1,2)}
    return dict(version=VERSION, scope="scripted-replies", tokens=None,
                cases=cases, methods=routes, by_cap=table, rows=runs)

def main():
    ap=argparse.ArgumentParser(description="按本地收件回执重算，模型用量未测。")
    ap.add_argument("--json",action="store_true")
    args=ap.parse_args()
    result=verify()
    if args.json:
        print(json.dumps(result,ensure_ascii=False,allow_nan=False))
        return
    print("同版原件核对完成 ·",VERSION,"· 模拟回答，真实时钟。Token 未测，不能据此判断降本。")
    for cap,plans in result["by_cap"].items():
        print(f"并发 {cap}   通过   漏提醒   迟提醒   多响   前台未达标   前台迟答   请求")
        for name,r in plans.items():
            print(f"{name:<11} {r['passed']}/8 {r['missed']:7} {r['late']:8} {r['extra']:6}"
                  f" {r['no_answer']:9} {r['late_answer']:9} {r['calls']:8}")
    print("用 comparison/verify_runs.py --json 查看各场、负载和接收时延。")

if __name__=="__main__":
    main()
