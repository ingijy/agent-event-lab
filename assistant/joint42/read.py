"""Recompute receipts, deadlines and billed usage, without a model, pip or network."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
SECOND = "ce0b600fcf675e58d9c12dc931ff862f27aadeadd085d6feb1e58f78eee3678a"
MANIFEST = "851da05e1f3b46ab2240a8a40b8025f78c42dfd3eb963e6ad2d55e63d4f1f4db"


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def read(path, expected):
    b = path.read_bytes()
    need(expected == sha256(b).hexdigest(), path.name + " changed")
    return json.loads(b)


def percent(a, b):
    return round(100*a/b, 3) if b else None


def cost_key(item):
    return item["start"], tuple(item["usage"] or []), item.get("finish"), item.get("error")


def reconcile(local):
    first, last, seen = {}, {}, {}
    for row in local["charges"]:
        n = row["number"]
        dest = first if "start" in row else last
        need(n not in dest, "duplicate bill")
        dest[n] = row
        need(n in first and first[n]["arm"] == row["arm"], "orphan charge")
    need(set(first) == set(last) == set(range(1, local["calls"]+1)), "missing charges")
    for n in first:
        item = {**first[n], **last[n]}
        seen.setdefault(item["arm"], Counter())[cost_key(item)] += 1
    want = ("chat", tuple(local["warm"]["usage"]), local["warm"]["finish_reason"], None)
    need(seen.pop("warm") == Counter([want]), "warm")
    return seen


def effects(scene, raw, targets, result):
    """Additional temporal checks. Only full deliveries count, echoes do not."""
    controls = {t["action"]: t for t in targets if t.get("action") in ("mute", "resume")}
    if not controls:
        return None
    order = {t["id"]: t for t in result["details"]}
    ack = raw["receiver"]
    start, stop = (controls[key]["row"] for key in ("mute", "resume"))
    need(start < stop, "reversed settings")
    close, restore = (order[controls[k]["id"]] for k in ("mute", "resume"))
    bound = raw["input_clock"][start-1]["accepted_us"]
    reopen = raw["input_clock"][stop-1]["accepted_us"]
    early = [order[t["id"]] for t in targets if t["kind"]=="mail" and t["row"]<start]
    later = [order[t["id"]] for t in targets if t["kind"]=="mail" and t["row"]>stop]
    other = [order[t["id"]] for t in targets if start<t["row"]<stop and t["kind"] in ("process","sensor")]
    muted = [r[5] for r in scene["steps"][start:stop-1] if r[1]=="mail" and r[4]]
    leaked = [i for i, r in enumerate(ack) if any(s in r["note"]["text"] for s in muted)]
    # A verified process shares the mailbox queue but uses a separate notification category.
    after_mute = [i for i, r in enumerate(ack) if bound <= r["ack_us"] < reopen and
                  r["note"]["kind"]=="push" and r["note"]["text"].startswith("来信 ")]
    armed = all(t["outcome"]=="on_time" for t in (close, restore))
    before = sum(t["outcome"]=="on_time" and ack[t["ack_index"]]["ack_us"] < bound for t in early)
    restored = sum(t["outcome"]=="on_time" and ack[t["ack_index"]]["ack_us"] >= reopen for t in later)
    unaffected = sum(t["outcome"]=="on_time" for t in other)
    ok = bool(armed and early and later and other and muted and before==len(early) and restored==len(later)
              and not leaked and not after_mute and unaffected==len(other))
    return dict(ok=ok,early=[before,len(early)],during_other=[unaffected,len(other)],after=[restored,len(later)],
                muted_arrivals=len(muted),muted_body=leaked,mail_push_in_mute=after_mute,controls_on_time=armed)


def timing(raw, graded):
    result = []
    for item in graded["details"]:
        i = item["row"]
        moment = raw["input_clock"][i-1]["offered_us"]
        occupied = [q for q in raw["requests"] if q["start_us"] <= moment < q["end_us"]]
        event = [q for q in occupied if q["kind"]=="event" and max(q["rows"]) < i]
        streamed = [q for q in event if q.get("chunks_us") and q["chunks_us"][0] <= moment < q["chunks_us"][-1]]
        chat = [q for q in occupied if q["kind"]=="chat"]
        info = dict(row=i, kind=item.get("action",item["kind"]), result=item["outcome"],
                    latency_ms=item.get("wait_ms"), prior_background=len(event),
                    background_full=len(event)==raw["slots"], between_fragments=len(streamed),
                    chat_calls=len(chat))
        if "ack_index" in item:
            k = item["ack_index"]
            real = raw["receiver"][k]
            need(real["note"]["admitted"] >= i and item["ack_ms"] == real["ack_us"]/1000,
                 "receipt link")
            info["receipt"] = k
        result.append(info)
    return result


def summarize(raw, scene, target, graded, stats):
    m = graded["metrics"]
    bill = graded["audit"]
    need(bill["ok"] and bill["same_speed"] and raw["live"] and m["input_valid"], "invalid service or inputs")
    need(bill["usage"]["total"] == m["total"] and bill["provider_usage"]["total"] == m["total"], "incomplete usage")
    for q in raw["requests"]:
        need(q["usage"] and "chunks_us" in q, "incomplete provider record")
    alerts = [t for t in graded["details"] if t["kind"]!="owner"]
    owners = [t for t in graded["details"] if t["kind"]=="owner"]
    deliveries = sum(r["note"]["kind"]=="push" for r in raw["receiver"])
    need(deliveries == m["extra"]+len(alerts)-m["missed"] == raw["summary"]["alerts"], "alert counts")
    def waits(rows):
        return stats([t["wait_ms"] for t in rows if "wait_ms" in t])
    supported = {t["row"]: t for t in target["targets"] if t["kind"] == "owner" and t.get("action") == "math"}
    ordinary = []
    for index, t in supported.items():
        grade = next(row for row in graded["details"] if row["id"] == t["id"])
        answers = [r for r in raw["receiver"] if r["note"]["kind"] == "answer"
                   and r["note"].get("answer_to") == t["seq"] and r["note"]["admitted"] >= index]
        observed = grade["outcome"] if grade["outcome"] != "missing" else "mismatch" if answers else "no_reply"
        timings = [(r["ack_us"] - 1000*t["earliest"])/1000 for r in answers]
        calls = [q for q in raw["requests"] if q["kind"]=="chat" and q.get("owner")==t["seq"]]
        for q in calls:
            need(q["chunks_us"] == sorted(q["chunks_us"])
                 and all(q["start_us"] <= k <= q["end_us"] for k in q["chunks_us"]), "chunk timing")
        # First token is the provider's, distinct from confirmed delivery at the receiver.
        ordinary.append(dict(row=index, outcome=observed, reference=t["value"], latency_ms=timings,
                            start_ms=[q["start_us"]/1000-t["earliest"]for q in calls],
                            first_ms=[q["chunks_us"][0]/1000-t["earliest"]for q in calls if q["chunks_us"]],
                            received=[r["note"]["text"] for r in answers]))
    observed = effects(scene, raw, target["targets"], graded)
    event = [r for r in raw["requests"] if r["kind"]=="event"]
    if raw["method"] == "direct":
        need(len(event)==len(raw["external"]) and all(len(q["rows"])==1 for q in event), "not per event")
    if raw["method"]=="direct":
        need(sorted(t["rows"][0]for t in event)==sorted(raw["external"]),"incomplete or duplicate input mapping")
    return dict(input=raw["input"],external=len(raw["external"]),urgent=waits(alerts),
                chat=waits([r for r in owners if r["action"]=="math"]),
                ordinary=ordinary,
                controls=waits([r for r in owners if r["action"]!="math"]),
                expected_alerts=len(alerts),prompt=sum(t["outcome"]=="on_time" for t in alerts),
                missing=m["missed"],late=m["late"],pushes=deliveries,extra=m["extra"],
                extra_pct=percent(m["extra"],deliveries),
                owner=[sum(t["outcome"]=="on_time" for t in owners),len(owners)],
                effects=observed,targets=timing(raw,graded),unsafe=m["unsafe"],invalid=m["invalid"],
                peak=m["peak"],slip_ms=m["slip_ms"],event_tokens=sum(sum(q["usage"]) for q in event),event_calls=len(event),calls=m["calls"],
                provider_tokens=m["total"],tokens=m["token_pair"],
                quality=bool(m["ok"] and (observed is None or observed["ok"])),
                extra_receipts=[raw["receiver"][i]["note"]["text"] for i in graded["extra"]])


def review(secondary=False):
    need(not secondary or SECOND, "没有第二款模型记录")
    root = HERE/("second" if secondary else "results")
    index=read(root/"manifest.json", SECOND if secondary else MANIFEST)
    def code(name, key):
        p=HERE/name
        need(sha256(p.read_bytes()).hexdigest()==index[key],"code mismatch")
        return runpy.run_path(str(p))
    run=code("joint.py","script")
    audit=code("B/audit.py","audit")["audit"]
    grader=code("portable/score.py","score")
    cases=run["BUNDLE"]
    variants=run["METHODS"]
    results={}
    for n in (1,2):
        folder=root/("c"+str(n))
        local=read(folder/"local.json",index["slots"][str(n)])
        need(local["slots"]==n and local["runner_parallel"]==[n] and not local["cloud"]
             and not local["truncated"] and local["complete"], "provider configuration")
        features={k:local[k] for k in ("model","sha256","quantization","version","context","temperature","max_tokens")}
        if n==1:
            model=features
        need(model==features, "different model")
        warm=sum(local["warm"]["usage"])
        remaining=reconcile(local)
        groups={}
        for key,(file, truth) in cases.items():
            scene=read(HERE/file,index["cases"][file])
            target=read(HERE/truth,index["cases"][truth])
            group={}
            for name in variants:
                group_id=key+"-"+name
                label=group_id+".json"
                raw=read(folder/label,local["raw"][label])
                need(raw["method"]==name and raw["slots"]==n and raw["wheel"]==index["wheel"],"arm identity")
                charges=Counter(cost_key(dict(q,start=q["kind"]))for q in raw["requests"])
                need(remaining.pop(group_id,Counter())==charges,"billed calls")
                result=run["grade"](raw,scene,target,grader,audit)
                group[name]=summarize(raw,scene,target,result,grader["stats"])
            direct=group["direct"]["provider_tokens"]
            for row in group.values():
                cost=row["provider_tokens"]
                row.update(save_pct=percent(direct-cost,direct),one_warm_pct=percent(direct-cost,direct+warm),
                           reached=(cost*5<=direct and row["quality"]))
            groups[key]=group
        need(not remaining and len(local["raw"])==len(variants)*len(cases),"unexpected jobs")
        summary={}
        for method in variants:
            rows=[g[method] for g in groups.values()]
            def total(k):
                return sum(row[k] for row in rows)
            def maximum(k):
                values=[row[k]["maximum"] for row in rows if row[k]["n"]]
                return max(values,default=None)
            baseline=sum(g["direct"]["provider_tokens"] for g in groups.values())
            amount=total("provider_tokens")
            summary[method]=dict(calls=total("calls"),tokens=amount,prompt=total("prompt"),
                     save_pct=percent(baseline-amount,baseline),one_warm_pct=percent(baseline-amount,baseline+warm),
                     expected=total("expected_alerts"),missed=total("missing"),late=total("late"),extra=total("extra"),
                     false_pct=percent(total("extra"),total("pushes")),pushes=total("pushes"),
                     owner=[sum(r["owner"][k] for r in rows) for k in (0,1)],
                     wrong_answer=sum(t["outcome"]=="mismatch" for r in rows for t in r["ordinary"]),
                     no_reply=sum(t["outcome"]=="no_reply" for r in rows for t in r["ordinary"]),
                     late_answer=sum(t["outcome"]=="late" for r in rows for t in r["ordinary"]),
                     max_alert=maximum("urgent"),max_controls=maximum("controls"),max_chat=maximum("chat"),
                     reached=all(r["reached"] for r in rows),
                     peak=max(row["peak"] for row in rows),
                     invalid=total("invalid"),unsafe=total("unsafe"),
                     input_tokens=sum(row["tokens"][0] for row in rows),
                     output_tokens=sum(row["tokens"][1] for row in rows),
                     event_calls=total("event_calls"),external=total("external"),
                     chat_tokens=total("provider_tokens")-total("event_tokens"),
                     ready_during_work=sum(t["prior_background"]>0 for r in rows for t in r["targets"] if t["kind"]=="math"),
                     interrupt_math=sum(t["result"]=="on_time" and t["prior_background"]>0 for r in rows for t in r["targets"] if t["kind"]=="math"),
                     chat_expected=sum(len(r["ordinary"]) for r in rows),
                     controls_expected=sum(t["kind"] in ("mute","resume") for r in rows for t in r["targets"]),
                     wait_start=grader["stats"]([v for row in rows for t in row["ordinary"] for v in t["start_ms"]]),
                     provider_first=grader["stats"]([v for row in rows for t in row["ordinary"] for v in t["first_ms"]]),
                     received_chat=grader["stats"]([v for row in rows for t in row["ordinary"] for v in t["latency_ms"]]),
                     received_alert=grader["stats"]([t["latency_ms"] for row in rows for t in row["targets"]
                          if t["kind"] in ("mail","process","sensor","correction") and t["latency_ms"] is not None]),
                     settings_delays=grader["stats"]([t["latency_ms"] for row in rows for t in row["targets"]
                          if t["kind"] in ("mute","resume") and t["latency_ms"] is not None]))
            pair=summary[method]
            need(pair["input_tokens"]+pair["output_tokens"] == pair["tokens"], "request totals")
        need(1+sum(x["calls"] for x in summary.values())==local["calls"],"all requests")
        results[str(n)]=dict(warm=warm,calls=local["calls"],total=warm+sum(x["tokens"] for x in summary.values()),
                             summary=summary,details=groups)
    return dict(model=model,slots=results)


def lines(items):
    print(items["model"]["model"])
    for n, data in items["slots"].items():
        print(n,"席 · 预热",data["warm"],"· 实付",data["total"],"· 模型请求",data["calls"])
        print("方案        运行用量  降幅%    准时/应达   漏收  迟到  多扰/实发  前台/应答")
        for name,r in data["summary"].items():
            print(f'{name:10} {r["tokens"]:6} {r["save_pct"]:7.3f}   {r["prompt"]:2}/{r["expected"]}'
                  f'      {r["missed"]:2}    {r["late"]:2}     {r["extra"]}/{r["pushes"]}       {r["owner"][0]}/{r["owner"][1]}')
        print("单次时延按计划输入到终端接收计，单位毫秒。仅统计实际收到的内容，另列未答和格式或答案错误。")
        for name in ("direct","focus"):
            item=data["summary"][name]
            print(name, "应到提醒 P95",item["received_alert"]["p95"],"问答首段 P95",item["provider_first"]["p95"],
                  "问答实收 P95",item["received_chat"]["p95"],"未答",item["no_reply"],"格式或内容错误",item["wrong_answer"])
        for label,group in data["details"].items():
            x=group["focus"]
            print("  ",label, x["provider_tokens"],"/",group["direct"]["provider_tokens"],
                  "成本与实收同时通过",x["reached"], x["extra_receipts"])
            for t in x["ordinary"]:
                if t["outcome"] != "on_time":
                    print("    本人提问", t["outcome"], "收到", t["received"], "参考值", t["reference"])


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--json",action="store_true")
    p.add_argument("--second",action="store_true",help="复算第二款本机模型的原始记录")
    args=p.parse_args()
    results=review(args.second)
    if args.json:
        print(json.dumps(results,ensure_ascii=False,allow_nan=False,indent=2))
    else:
        lines(results)
