"""Reconcile retained scores and live SDK actions. No model, service or private inbox."""
from pathlib import Path
from hashlib import sha256
import json
import runpy
import sys

ROOT=Path(__file__).resolve().parent
PROOF=ROOT/"transfer"

def need(ok,text):
    if not ok:
        raise SystemExit("证据核对未通过 · "+text)

def read(p):
    return json.loads(p.read_bytes())

def load(name):
    return runpy.run_path(str(ROOT/name))

def turn_key(x):
    return {k:x[k] for k in ("request","observed","after","seen","target","result","notes")}

def main(installed):
    need(sys.flags.isolated and sys.dont_write_bytecode and __debug__, "请用 -I -B -X utf8，保留断言")
    job=load("joint.py")
    audit=load("B/audit.py")["audit"]
    old=load("portable/score.py")
    scorer=load("physical_score.py")
    wheel=scorer["WHEEL"]
    transfer=read(PROOF/"C4-first.json")
    case=read(PROOF/"C4-review.json")
    need(case["wheel"]==wheel and case["source"]==sha256((PROOF/"C4-first.json").read_bytes()).hexdigest()
         and transfer["input"]==sha256((PROOF/"samples.json").read_bytes()).hexdigest(),"换批版本")
    if installed:
        toolkit,_,_=job["portable"]()
        run=load("transfer/controls.py")["run"]
        again=run(PROOF/"samples.json")
        need(list(map(turn_key,again["rows"]))==list(map(turn_key,transfer["rows"])),"首次回执、状态或动作结果变动")
        # Require the whole receiver result, not just the presence of the right value.
        scene=read(PROOF/"stock/scene.json")
        target=read(PROOF/"stock/goal.json")
        toolkit["bind"](scene,target,scorer["tag"](scene))
        d=job["run_one"](scene,"focus",1)
        result=job["grade"](d,scene,target,scorer,audit)
        need(d["wheel"]==wheel and not d["live"] and not d["requests"] and result["audit"]["ok"]
             and result["metrics"]["ok"],"新单位和一次查阅")
        print("当前安装件已复现原输入的动作和遗漏。换成件，3 个提醒和 4 次本人操作均已及时、正确送达。")
        return
    same=0
    for collection in ("results","second"):
        base=ROOT/collection
        for cap in ("c1","c2"):
            for key,(name,goals) in job["BUNDLE"].items():
                x,y=read(ROOT/name),read(ROOT/goals)
                for route in job["METHODS"]:
                    d=read(base/cap/(key+"-"+route+".json"))
                    a=old["score"](d,x,y)
                    b=scorer["score"](d,x,y)
                    need(a==b and d["wheel"]==wheel,"原有实测分歧 "+key+" "+route)
                    same+=1
    print(f"旧评分与新评分在 {same} 份实测记录上完全一致。")
    stock=PROOF/"stock"
    x,y=read(stock/"scene.json"),read(stock/"goal.json")
    d=read(stock/"first-receipts.json")
    need(d["wheel"]==wheel and d["input"]==scorer["tag"](x)==y["input"],"新输入和实收")
    for mod,wanted in [(old,(1,1,1)),(scorer,(0,0,0))]:
        z=mod["score"](d,x,y)["metrics"]
        need(tuple(z[k] for k in ("missed","extra","no_answer"))==wanted,"更换单位时的判定")
    t=next(g for g in y["targets"] if g["kind"]=="sensor")
    note=next(r["note"]for r in d["receiver"] if "当前为8件" in r["note"]["text"] and r["note"]["kind"]=="push")
    need(scorer["physical"](note,t,x["meter"]),"传感器实收不匹配")
    for f,to in (("8件","8格"),("8件","8件/秒"),("8件","18件"),("配件柜","乙柜"),("312 ms","311 ms")):
        forged=dict(note,text=note["text"].replace(f,to))
        need(not scorer["physical"](forged,t,x["meter"]),"错配未被发现")
    need(not scorer["physical"](dict(note,reference="R1"),t,x["meter"]),"来源错误")
    print("同一批实收用登记单位、量名和采样时刻复核，纠正漏报、误扰、未答各 1 次。错单位、错数、错时刻和错误来源未获通过。")
    counts={}
    for row,item in zip(transfer["rows"],case["rows"],strict=True):
        kind=row["target"]["action"]
        need(item["target"]==row["target"] and item["response"]==row["notes"]
            and item["automatic"]==row["result"]["ok"],"逐句记录")
        counts.setdefault(kind,[0,0,0])
        counts[kind][0]+=item["automatic"]
        counts[kind][1]+=item["manual"]
        counts[kind][2]+=1
    print("未调试话语按 原自动判定 / 逐句保守复核 / 要求数 列出。复核记录由工程侧填写。")
    for kind,title in (("set","设值"),("show","查阅"),("clear","撤销"),("no_change","保持并解释")):
        print(title,*counts[kind])
    for provider in ("8","3"):
        for n in ("1","2"):
            row=read(PROOF/"busy"/(provider+"-"+n+".json"))
            print(f"{provider}B 并发 {n}，群聊摘选中插话。")
            for tag in ("original","changed"):
                v=row[tag]
                print(tag, "后台调用在途",v["concurrent"],"实际答复",
                      [k["text"] for k in v["writes"]if k["kind"]=="answer"],
                      "时延毫秒",v["from_plan_ms"]["answer"],"同时满足",v["verified"])

if __name__=="__main__":
    need(sys.argv[1:] in ([],["--installed"]),"参数不支持")
    main(bool(sys.argv[1:]))
