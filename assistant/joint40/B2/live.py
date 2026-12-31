"""Run one dev40 slot setting. Offline unless model, loopback port and slots are explicit."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import runpy
import sys
from threading import Lock
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
ORDER = ("focus", "selective", "direct", "simple", "batch")


def options():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cases = p.add_mutually_exclusive_group()
    cases.add_argument("--case", choices=(*JOINT["BUNDLE"], "all"), default="quiet")
    cases.add_argument("--input", type=Path, help="自编合成场景 JSON，替换内置场景")
    p.add_argument("--target", type=Path, help="自编场景的可选判据 JSON")
    p.add_argument("--method", choices=(*JOINT["METHODS"], "all"), default="focus")
    p.add_argument("--model", help="已在本机服务可用的模型名")
    p.add_argument("--port", type=int, help="可信 127.0.0.1 服务端口")
    p.add_argument("--slots", type=int, choices=(1, 2), help="受控默认 1，实模必填")
    p.add_argument("--output", required=True, type=Path, help="尚不存在的输出目录")
    a = p.parse_args()
    if a.target and not a.input:
        p.error("--target 须与 --input 合用")
    if a.model is not None or a.port is not None:
        if not (a.model and a.model.strip() and a.port and 1 <= a.port <= 65535 and a.slots):
            p.error("实模须同时指定 --model、--port 1 至 65535 和 --slots 1 或 2")
    a.slots = a.slots or 1
    return a


def write(path, value):
    with path.open("x", encoding="utf8", newline="\n") as f:
        json.dump(value, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        f.write("\n")


class Provider:
    real = True

    def __init__(self, args):
        from eventlab.model import LocalModel
        self.model = LocalModel(args.model, args.port, structured=True, cancel_replaced=False, max_tokens=256)
        self.path, self.lock, self.n, self.arm = args.output/"charges.jsonl", Lock(), 0, "warm"

    def record(self, **values):
        with self.path.open("a", encoding="utf8", newline="\n") as f:
            f.write(json.dumps(dict(arm=self.arm, **values), allow_nan=False) + "\n")

    def observe(self, job, observe):
        with self.lock:
            self.n += 1
            number = self.n
            self.record(number=number, start=job.kind)
        try:
            reply = self.model(job, on_content=observe)
        except BaseException as exc:
            with self.lock:
                self.record(number=number, error=type(exc).__name__, usage=getattr(exc, "usage", None))
            raise
        with self.lock:
            self.record(number=number, finish=reply.finish_reason, usage=reply.usage)
        return reply

    def warm(self, out):
        from eventlab.domain import Event
        from eventlab.model import Job
        job = Job("chat", 0, (Event(0, "chat", "warm", 1, "只回复一个好字。"),))
        start = perf_counter_ns()
        answer = self.observe(job, None)
        write(out/"warm.json", dict(reply=asdict(answer), elapsed_us=(perf_counter_ns()-start)//1000))
        if not answer.usage or answer.finish_reason != "stop":
            raise RuntimeError("预热未正常完成或缺少用量")
        print("预热单列", sum(answer.usage), "Token", flush=True)
        return sum(answer.usage)


def execute(a):
    toolkit, stream, grader = JOINT["portable"]()
    names = tuple(JOINT["BUNDLE"]) if a.case == "all" else (a.case,)
    order = ORDER if a.slots == 1 else ORDER[::-1]
    methods = order if a.method == "all" else (a.method,)
    cases = {}
    for name in (("custom",) if a.input else names):
        if a.input:
            source, goals = a.input, a.target
        else:
            source, goals = (ROOT/file for file in JOINT["BUNDLE"][name])
        scene = toolkit["read"](source)
        stream.validate(scene)
        JOINT["check"](scene["steps"][0][0] >= 0, "场景开始时间")
        target = toolkit["read"](goals) if goals else None
        if goals:
            toolkit["bind"](scene, target, stream.tag(scene))
        cases[name] = (scene, target)

    out = a.output
    out.mkdir()  # refuse an existing path before any inference
    live = a.model is not None
    plan = dict(live=live, model=a.model, slots=a.slots, methods=methods, cases=list(cases),
                package=JOINT["INDEX"], wheel=grader["WHEEL"])
    write(out/"plan.json", plan)
    for name, (scene, target) in cases.items():
        write(out/(name+".input.json"), scene)
        if target is not None:
            write(out/(name+".target.json"), target)
    results, arm = [], "warm"
    try:
        provider = Provider(a) if live else None
        warm = provider.warm(out) if live else None
        for name, (scene, target) in cases.items():
            for method in methods:
                arm = name + "-" + method
                if live:
                    provider.arm, before = arm, provider.n
                raw = JOINT["run_one"](scene, method, a.slots, provider, trace=live)
                path = out/(arm+".json")
                write(path, raw)
                if live and provider.n - before != len(raw["requests"]):
                    raise RuntimeError("实调次数与请求记录不符")
                if target is not None:
                    result = JOINT["grade"](raw, scene, target, grader, AUDIT)
                else:
                    result = dict(audit=AUDIT(raw, scene))
                    if method != "selective" and "failure" not in raw:
                        grader["identity"](raw, scene, None)
                write(out/(arm+".score.json"), result)
                audit, metrics = result["audit"], result.get("metrics", {})
                state = ("运行错误" if not audit["ok"] else "未给判据" if target is None
                         else "通过" if metrics["ok"] else "策略未达标")
                cost = audit["usage"]
                results.append(dict(case=name, method=method, raw=JOINT["digest"](path), status=state,
                                    usage=cost, metrics=metrics, savings=None))
                print(arm, state, cost["calls"], "次", cost["total"] if cost["total"] is not None else "未知",
                      "Token", flush=True)
                if not audit["ok"]:
                    raise RuntimeError("运行或核账未通过，见该路原始记录和 .score.json")
    except BaseException as exc:
        write(out/"failure.json", dict(arm=arm, error=type(exc).__name__, completed=results))
        raise

    if live and a.method == "all" and all(r["usage"]["total"] is not None for r in results):
        direct = {r["case"]: r["usage"]["total"] for r in results if r["method"] == "direct"}
        for r in results:
            base = direct[r["case"]]
            if base:
                r["savings"] = 1 - r["usage"]["total"] / base
    write(out/"summary.json", dict(**plan, warm_tokens=warm, runs=results))
    return int(any(r["status"] == "策略未达标" for r in results))


if __name__ == "__main__":
    try:
        JOINT = runpy.run_path(str(ROOT / "joint.py"))
        AUDIT = runpy.run_path(str(ROOT / "B/audit.py"))["audit"]
        raise SystemExit(execute(options()))
    except Exception as exc:
        print("运行错误", type(exc).__name__, str(exc)[:200], file=sys.stderr)
        raise SystemExit(2)
