"""Recompute receipts, deadlines and billed usage, without a model, pip or network."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
import runpy

HERE = Path(__file__).resolve().parent
MANIFEST = "868c2ce96e6a757262b304084a8a81623c7b21c751280585ffdd177b6da85188"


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
    want = Counter(("chat", tuple(item["usage"]), item["finish_reason"], None) for item in local["warmups"])
    need(seen.pop("warm") == want, "warm")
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
    matched = [i for i, r in enumerate(ack) if any(s in r["note"]["text"] for s in muted)]
    # A redelivery inside mute cannot turn an earlier valid receipt into a disclosure.
    leaked = [i for i in matched if ack[i]["ack_us"] >= bound]
    earlier_match = [i for i in matched if ack[i]["ack_us"] < bound]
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
                muted_arrivals=len(muted),muted_body=leaked,before_mute_match=earlier_match,mail_push_in_mute=after_mute,controls_on_time=armed)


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
    need(raw["live"] and bill["provider_match"] and bill["peak_ok"], "invalid provider")
    comparable=bool(bill["ok"] and bill["same_speed"] and m["input_valid"])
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
    return dict(input=raw["input"],prohibited=graded["unsafe"],external=len(raw["external"]),urgent=waits(alerts),
                chat=waits([r for r in owners if r["action"]=="math"]),
                ordinary=ordinary,
                controls=waits([r for r in owners if r["action"]!="math"]),
                expected_alerts=len(alerts),prompt=sum(t["outcome"]=="on_time" for t in alerts),
                missing=m["missed"],late=m["late"],pushes=deliveries,extra=m["extra"],
                extra_pct=percent(m["extra"],deliveries),
                owner=[sum(t["outcome"]=="on_time" for t in owners),len(owners)],
                outcome_errors=graded["wrong"],effects=observed,targets=timing(raw,graded),unsafe=m["unsafe"],invalid=m["invalid"],
                peak=m["peak"],slip_ms=m["slip_ms"],event_tokens=sum(sum(q["usage"]) for q in event),event_calls=len(event),calls=m["calls"],
                provider_tokens=m["total"],tokens=m["token_pair"],
                comparable=comparable, audit_errors=bill["errors"], score_ok=m["ok"],
                quality=bool(comparable and m["ok"] and (observed is None or observed["ok"])),
                extra_receipts=[raw["receiver"][i]["note"]["text"] for i in graded["extra"]])


def pressure_run(root,index,probe,n,model):
    folder=root/"busy"/("c"+str(n))
    local=read(folder/"local.json",index["busy"][str(n)])
    need(local["slots"]==n and local["runner_parallel"]==[n] and not local["cloud"]
         and not local["truncated"] and local["complete"], "pressure settings")
    need({k:local[k] for k in model}==model, "different pressure model")
    raw=read(folder/"sustained.json",local["raw"]["sustained.json"])
    need(raw["live"] and raw["slots"]==n and raw["plan"]==probe["_plan"](),"pressure run")
    remaining=reconcile(local)
    charges=Counter(cost_key(dict(q,start=q["kind"])) for q in raw["requests"])
    need(remaining.pop("sustained",Counter())==charges and not remaining,"pressure trace")
    need(len(raw["requests"])+len(local["warmups"])==local["calls"],"pressure calls")
    audit=probe["audit"](raw)
    usage=audit["model"]["token_pair"]
    warm=sum(sum(w["usage"]) for w in local["warmups"])
    measured=sum(sum(r["usage"]) for r in raw["requests"] if r.get("usage") is not None)
    need(usage is not None and sum(usage)==measured and not audit["model"]["unknown"],"pressure billing")
    return dict(warm=warm,calls=local["calls"],warm_calls=len(local["warmups"]),tokens=measured,total=warm+measured,
                receipt_count=len(raw["receipts"]),audit=audit)


def interrupted(local, n, model, index, sequence):
    """Partial charges survive separately. Never infer a cost for an unfinished reply."""
    if n == 1:
        need("interrupted" not in local, "unexpected interruption")
        return None
    doc = local["interrupted"]
    need(doc["slots"] == n == 2 and doc["wheel"] == index["wheel"] and doc["version"] == index["version"]
         and doc["model"] == model["model"] and local["attempt_total"] is None and doc["total_tokens"] is None,
         "interrupted attempt identity")
    need(doc["retained"] == sequence[:25] and doc["arm"] == sequence[25] == "new-linger", "interruption boundary")
    starts, ends = {}, {}
    for item in doc["extra"]:
        number = item["number"]
        need(item["arm"] == doc["arm"], "interrupted arm")
        if "start" in item:
            need(number not in starts, "duplicate interrupted request")
            starts[number] = item
        else:
            need(number in starts and number not in ends and len(item["usage"]) == 2,
                 "orphan interrupted receipt")
            ends[number] = item
    tokens = [sum(e["usage"][k] for e in ends.values()) for k in range(2)]
    missing = sorted(set(starts)-set(ends))
    need(tokens == doc["known_tokens"] and len(starts) == doc["starts_recorded"]
         and len(ends) == doc["receipts"] and missing == doc["pending_numbers"] and missing
         and doc["unreadable_trailing_bytes"] > 0, "interrupted attempt accounting")
    return dict(arm=doc["arm"], starts_min=len(starts), with_usage=len(ends), unfinished=missing,
                known_input=tokens[0], known_output=tokens[1], known_tokens=sum(tokens), total=None)


def review():
    root = HERE / "results"
    index=read(root/"manifest.json", MANIFEST)
    need(index["version"] == "0.4.0.dev51" and index["wheel"] == "669ebabfa7445b9f7f829cb03b3cb696aeaa67a6390070b0ca519d7b7991183f", "release")
    whl = HERE.parent / "agent_event_lab-0.4.0.dev51-py3-none-any.whl"
    need(sha256(whl.read_bytes()).hexdigest()==index["wheel"],"wheel")
    for name, digest in index["cases"].items():
        need((HERE/name).resolve().is_relative_to(HERE) and sha256((HERE/name).read_bytes()).hexdigest()==digest, name)
    def code(name, key):
        p=HERE/name
        need(sha256(p.read_bytes()).hexdigest()==index[key],"code mismatch")
        return runpy.run_path(str(p))
    run=code("joint.py","script")
    audit=code("B/audit.py","audit")["audit"]
    grader=code("portable/score.py","score")
    index["supplement"]="f0e54a759988b19484e3854c2d552927bbec713a4351491fd8aedeac7b937487"
    probe=code("../pressure/streaming.py","streaming")
    supplement=code("supplement.py","supplement")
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
        warm=sum(sum(w["usage"]) for w in local["warmups"])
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
                if result["metrics"]["missed"] and group[name]["comparable"]:
                    checks=supplement["inspect"](raw,scene,target,grader,audit)
                    group[name]["paired"]=checks.get("explained_pairs",0)
            direct=group["direct"]["provider_tokens"]
            paired=group["direct"]["comparable"]
            for row in group.values():
                cost=row["provider_tokens"]
                row.update(save_pct=percent(direct-cost,direct),one_warm_pct=percent(direct-cost,direct+warm),
                           pair_valid=bool(row["comparable"] and paired),
                           reached=bool(cost*5<=direct and row["quality"] and paired))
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
            pair.update(valid_pairs=sum(r["pair_valid"] for r in rows), alerts_paired=sum(r.get("paired",0) for r in rows),
                        score_passed=sum(r["score_ok"] for r in rows), quality_passed=sum(r["quality"] for r in rows),
                        jointly_passed=sum(r["reached"] for r in rows),
                        effect_passed=sum(bool(r["effects"] and r["effects"]["ok"]) for r in rows),
                        effect_count=sum(r["effects"] is not None for r in rows),
                        on_time_math=sum(t["result"]=="on_time" for r in rows for t in r["targets"] if t["kind"]=="math"),
                        on_time_controls=sum(t["result"]=="on_time" for r in rows for t in r["targets"] if t["kind"] in ("mute","resume")))
            need(pair["input_tokens"]+pair["output_tokens"] == pair["tokens"], "request totals")
        need(len(local["warmups"])+sum(x["calls"] for x in summary.values())==local["calls"],"all requests")
        sequence = [s+"-"+m for s in cases for m in (variants if n==1 else reversed(variants))]
        loss = interrupted(local, n, model, index, sequence)
        completed = warm + sum(x["tokens"] for x in summary.values())
        for name, row in summary.items():
            partial = loss if loss and loss["arm"].endswith("-" + name) else None
            row["all_attempt_tokens"] = None if partial else row["tokens"]
            row["all_attempt_tokens_min"] = row["tokens"] + (partial["known_tokens"] if partial else 0)
            row["all_attempt_save_pct"] = None if partial else row["save_pct"]
            if partial:
                row["reached"] = False
        results[str(n)]=dict(interrupted=loss, all_attempt_tokens=None if loss else completed,
                             known_including_interrupted=completed+(loss["known_tokens"] if loss else 0),warm=warm,calls=local["calls"],total=warm+sum(x["tokens"] for x in summary.values()),
                             summary=summary,details=groups, warm_calls=len(local["warmups"]),
                             pressure=pressure_run(root,index,probe,n,model))
    return dict(model=model,slots=results)


def lines(data):
    print(data["model"]["model"], "·", data["model"]["quantization"])
    for n, item in data["slots"].items():
        print("并发",n,"· 六路完整场与共用预热合计",item["total"],"Token · 其中预热",item["warm"])
        loss=item["interrupted"]
        if loss:
            print(f"另计中断的 {loss['arm']}。至少发起 {loss['starts_min']} 次，有 {loss['with_usage']} 份回执，"
                  f"已知 {loss['known_tokens']} Token，完整成本未知。下表仅列完成场。")
        print("方案       Token   降幅%   及时/应达   漏报  迟报   误扰/实发   前台正确   联合达标")
        for name,r in item["summary"].items():
            print(f'{name:<11}{r["tokens"]:6}  {r["save_pct"]:7.3f}  {r["prompt"]:3}/{r["expected"]}    '
                  f'{r["missed"]:3}   {r["late"]:3}   {r["extra"]:2}/{r["pushes"]:<3}      '
                  f'{r["owner"][0]:2}/{r["owner"][1]}       {r["jointly_passed"]}/{len(item["details"])}')
            if r["all_attempt_tokens"] is None:
                print("本路含中断重试的开销至少", r["all_attempt_tokens_min"], "Token，总降幅未知。")
            if r["valid_pairs"] != len(item["details"]):
                print("有不满足时钟或输入条件的场次，降幅只作原始计量。")
        b=item["pressure"]
        a=b["audit"]
        print("另测持续输入，含预热",b["total"],"Token。在摘要请求中提交并按时答对",
              a["live_questions_during_digest"],"/",a["questions"],"。问题",a["issues"])

def main():
    ap=argparse.ArgumentParser(description="离线复算本机实测。读取收件、请求和计量记录，无需模型。")
    ap.add_argument("--json",action="store_true")
    args=ap.parse_args()
    need(sys.flags.isolated and sys.dont_write_bytecode and __debug__,"请使用 -I -B")
    measurements={"live8":review()}
    if args.json:
        print(json.dumps(measurements,ensure_ascii=False,allow_nan=False))
    else:
        print("同版实测复算完成。各行用量为本路任务，预热和另测分列。")
        for one in measurements.values():
            lines(one)
        print("联合达标要求同场降幅至少 80%，且收件、任务、时限和输入审计同时通过。")

if __name__=="__main__":
    main()
