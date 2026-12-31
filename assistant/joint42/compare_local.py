"""Run a new local trial, keeping inputs, replies and receiver acknowledgements separate."""
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from threading import Lock
from time import perf_counter_ns
import argparse
import json
import re
import runpy
import sys

HERE = Path(__file__).resolve().parent
RUNNER = "2becad56aa8e506a5811beff7d17448bae8815b84d52299088dcc91c826ff028"
AUDIT = "9b5f40446387a28331c763a99272d4e33f5e14564917cce8478e18afcd1908a3"
PIN = "33c615e67cf36eb094cfffed76a485e0b08cd270f80f36907710f4c289d23310"

def need(ok, msg):
    if not ok:
        raise ValueError(msg)

def library(name, pin):
    p = HERE / name
    need(p.resolve() == p and sha256(p.read_bytes()).hexdigest() == pin, f"{name} 校验失败")
    return runpy.run_path(str(p))

def save(p, obj):
    with p.open("x", encoding="utf8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        f.write("\n")
    return sha256(p.read_bytes()).hexdigest()

class Local:
    """Independent log of every model call, including unfinished attempts."""
    real = True

    def __init__(self, folder, model):
        self.path = folder / "calls.jsonl"
        self.model = model
        self.lock = Lock()
        self.n = 0
        self.usage = []
        self.active = 0
        self.peak = 0

    def record(self, **row):
        with self.path.open("a", encoding="utf8", newline="\n") as f:
            print(json.dumps(row, ensure_ascii=False, allow_nan=False), file=f)

    def observe(self, job, observer):
        with self.lock:
            self.n += 1
            i = self.n
            self.record(number=i, start=job.kind)
            self.active += 1
            self.peak = max(self.peak, self.active)
        tick = perf_counter_ns()
        result = dict(error="interrupted",usage=None)
        try:
            answer = self.model(job, on_content=observer)
            result = dict(usage=answer.usage, finish=answer.finish_reason)
            return answer
        except BaseException as exc:
            result = dict(usage=getattr(exc, "usage", None), error=type(exc).__name__)
            raise
        finally:
            with self.lock:
                self.active -= 1
                self.usage.append(result["usage"])
                self.record(number=i, elapsed_us=(perf_counter_ns()-tick)//1000, **result)

def comparison(job, toolkit, grader, audit, args, scene, target, cap, method):
    out = args.out / f"c{cap}-{method}"
    out.mkdir()
    if args.simulate:
        source = None
    else:
        from eventlab.model import LocalModel
        source = Local(out, LocalModel(args.model, args.port, structured=True, max_tokens=256))
    raw = job["run_one"](scene, method, cap, source, trace=source is not None)
    trace = save(out / "receipts.json", raw)
    need(raw["input"] == grader["tag"](scene) and raw["wheel"] == PIN, "版本或输入不一致")
    need(raw["slots"] == cap and raw["method"] == method, "比较条件不同")
    if source is not None:
        need(not source.active and source.peak <= cap, "调用仍在运行或并发超限")
        expected = Counter(tuple(q["usage"] or ()) for q in raw["requests"])
        need(expected == Counter(tuple(u or ()) for u in source.usage), "调用账不一致")
    result = (job["grade"](raw, scene, target, grader, audit) if target is not None
              else {"audit":audit(raw, scene)})
    sha = save(out / "observed.json", result)
    check = result["audit"]
    need(check["ok"] and check["same_speed"] and "failure" not in raw, "输入或调用不完整，请查本次原始记录")
    if method == "direct":
        groups = [r["rows"] for r in raw["requests"] if r["kind"] == "event"]
        need(all(len(g)==1 for g in groups) and sorted(g[0] for g in groups)==raw["external"],
             "逐条方案没有覆盖每件外部输入一次")
    score = result.get("metrics")
    tokens = None
    if source is not None:
        need(all(t is not None for t in source.usage), "存在未返回用量的请求")
        tokens = sum(map(sum,source.usage))
        need(tokens == check["usage"]["total"] == check["provider_usage"]["total"], "使用量不完整")
    key = dict(slots=cap, method=method, requests=len(raw["requests"]), tokens=tokens,
               peak=raw["peak"], receipts=trace, observed=sha, score=score,
               alerts=raw["summary"]["alerts"])
    if score is not None:
        need(score["input_valid"], "输入到达超出容差，详见实收")
        entries = result["details"]
        key.update(
            on_time=sum(t["kind"]!="owner" and t["outcome"]=="on_time" for t in entries),
            owner_ok=sum(t["kind"]=="owner" and t["outcome"]=="on_time" for t in entries),
            latency_ms=grader["stats"]([t["wait_ms"] for t in entries if
                                    t["kind"]!="owner" and "wait_ms" in t]))
    return key

def run(args):
    need(sys.flags.isolated and sys.dont_write_bytecode and __debug__,"请用 -I -B -X utf8，保留断言")
    need(not args.out.exists(), "请给新的输出目录")
    need(not args.target or args.input, "自备目标需要自备输入")
    need(0 < args.port <= 65535, "端口无效")
    if not args.simulate:
        need(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.:/-]{0,95}", args.model or ""), "请指定本机已提供服务的模型名")
    job = library("joint.py", RUNNER)
    audit = library("B/audit.py", AUDIT)["audit"]
    toolkit, stream, _ = job["portable"]()
    grader = library("physical_score.py","73a7ca8857ae46994a77a461ac536527e8da2937bb211407136da7ec438ff642")
    if args.input:
        scene = toolkit["read"](args.input)
        target = toolkit["read"](args.target) if args.target else None
    else:
        f, t = job["BUNDLE"][args.case or "brief"]
        scene = toolkit["read"](HERE / f)
        target = toolkit["read"](HERE / t)
    stream.validate(scene)
    for row in scene["steps"]:
        if row[1]=="once":
            need(re.fullmatch(r"只查一次来信 [^ ]{2,40}", row[2]),"once 须给整句，例如「只查一次来信 工具车」")
    key = grader["tag"](scene)
    if target is not None:
        toolkit["bind"](scene, target, key)
    routes = list(args.routes)
    need(len(routes)==len(set(routes)), "方案重复")
    if "linger" in routes:
        stream.entrance(scene)   # Requires an exact archived decision for this stream.
    caps = (1,2) if args.slots=="both" else (int(args.slots),)
    args.out.mkdir()
    meta = dict(input=key, wheel=PIN, routes=routes, caps=caps, live=not args.simulate,
                model=args.model, target=grader["tag"](target) if target is not None else None,
                tuning="per-request local 127.0.0.1, temperature=0, max_tokens=256, no retry",
                scope="client concurrency only, server configuration not independently measured")
    save(args.out/"plan.json",meta)
    save(args.out/"scene.json",scene)
    if target is not None:
        save(args.out/"target.json",target)
    data = []
    for cap in caps:
        # One separately billed warm-up per cap for a live run.
        warm = None
        if not args.simulate:
            from eventlab.domain import Event
            from eventlab.model import Job, LocalModel
            folder = args.out / f"c{cap}-warm"
            folder.mkdir()
            source = Local(folder, LocalModel(args.model, args.port, structured=True, max_tokens=256))
            reply = source.observe(Job("chat",0,(Event(0,"chat","warm",1,"只回复一个好字。"),)),None)
            save(folder / "reply.json",asdict(reply))
            need(reply.usage and reply.finish_reason=="stop","预热不完整，未继续")
            warm = sum(reply.usage)
        block = []
        for method in (routes if cap==1 else reversed(routes)):
            print(f"并发 {cap} · {method}", flush=True)
            item = comparison(job,toolkit,grader,audit,args,scene,target,cap,method)
            block.append(item)
            print(f'终端主动提醒 {item["alerts"]}，实际请求 {item["requests"]}，'
                  + ("模拟，无实测用量" if args.simulate else f'Token {item["tokens"]}'))
            if item["score"] is not None:
                g=item["score"]
                print(f'及时 {item["on_time"]}/{g["alerts"]}，漏 {g["missed"]}，迟 {g["late"]}，'
                      f'多扰 {g["extra"]}，本人操作 {item["owner_ok"]}/{g["owner"]}')
        base = next((s["tokens"] for s in block if s["method"]=="direct"),None)
        if base:
            for s in block:
                s["saved_pct"] = round(100*(base-s["tokens"])/base,3)
                s["saved_one_warm_pct"] = round(100*(base-s["tokens"])/(base+warm),3)
            print("相对逐条的运行用量降幅", {s["method"]:s["saved_pct"] for s in block})
        data.append(dict(slots=cap, warm=warm, results=block))
    save(args.out/"summary.json",data)
    print("已保存逐次记录。完成采集不代表达到质量目标。")

def main():
    cli=argparse.ArgumentParser(allow_abbrev=False,description="只用合成数据。原文和回答将保存在指定的新目录。")
    mode=cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--simulate",action="store_true",help="受控程序，不调用模型，不产生实测用量")
    mode.add_argument("--model",help="显式将合成内容交给本机已经启动的兼容模型。不会下载或启动服务")
    cli.add_argument("--port",type=int,default=11434)
    group=cli.add_mutually_exclusive_group()
    group.add_argument("--case",choices=["brief","quiet","sound","shadow","new","fresh"])
    group.add_argument("--input",type=Path)
    cli.add_argument("--target",type=Path)
    cli.add_argument("--routes",nargs="+",choices=["focus","rule_first","simple","batch","linger","direct"],default=["focus","direct"])
    cli.add_argument("--slots",choices=("1","2","both"),default="both")
    cli.add_argument("--out",type=Path,required=True)
    try:
        run(cli.parse_args())
    except (ValueError, AssertionError, KeyError, OSError, RuntimeError, TypeError, IndexError, AttributeError) as exc:
        raise SystemExit(f"未完成 · {type(exc).__name__} · {exc}") from None

if __name__=="__main__":
    main()
