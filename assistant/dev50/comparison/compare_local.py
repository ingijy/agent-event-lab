"""Run selected methods on identical synthetic inputs through the bundled joint.py."""
import argparse
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from http.client import HTTPConnection
from importlib.metadata import version
import json
from pathlib import Path
import re
import runpy
import sys
from threading import Lock
from time import perf_counter_ns


HERE = Path(__file__).resolve().parent
RUNNER = "188fdc780b92415e936f941fcbe27d570629ade078a54cdb495343cf4515a663"
AUDIT = "9b5f40446387a28331c763a99272d4e33f5e14564917cce8478e18afcd1908a3"
OPTIONS = dict(structured=True, cancel_replaced=False, max_tokens=256, timeout=30)


class Invalid(ValueError):
    """Only these fixed, path-free diagnostics are printed."""


def need(ok, why):
    if not ok:
        raise Invalid(why)


def library(name, pin):
    path = HERE / name
    need(path.resolve() == path and sha256(path.read_bytes()).hexdigest() == pin, name + " 校验失败")
    return runpy.run_path(str(path))


def save(path, data):
    payload = (json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode()
    with path.open("xb") as f:
        f.write(payload)
    return sha256(payload).hexdigest()


def local_model(name, port):
    """Read only the advertised model list. No credentials, redirects or service startup."""
    from eventlab.model import LocalModel
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", "/v1/models")
        with conn.getresponse() as res:
            need(res.status == 200, "本机模型列表不可用")
            data = res.read(2_000_001)
            need(len(data) <= 2_000_000, "模型列表过大")
    finally:
        conn.close()
    matches = [m for m in json.loads(data)["data"] if m.get("id") == name]
    need(len(matches) == 1, "请给出本机已提供的唯一模型全名")
    item = matches[0]
    need(not any(item.get(k) for k in ("remote_host", "remote_model", "remote", "cloud", "is_remote", "is_cloud"))
         and item.get("local") is not False, "不接受远程模型")
    return LocalModel(name, port, **OPTIONS)


class Local:
    """Persist starts and completions independently, even when a run cannot return a log."""
    real = True

    def __init__(self, client, journal):
        self.client, self.journal, self.lock = client, journal, Lock()
        self.calls = []
        self.active = self.peak = 0

    def record(self, row):
        print(json.dumps(row, allow_nan=False), file=self.journal, flush=True)

    def observe(self, job, observer):
        with self.lock:
            row = dict(number=len(self.calls) + 1, kind=job.kind)
            self.calls.append(row)
            self.record(row)
            self.active += 1
            self.peak = max(self.peak, self.active)
        start = perf_counter_ns()
        try:
            reply = self.client(job, on_content=observer)
            row.update(finish=reply.finish_reason, usage=reply.usage)
            return reply
        except BaseException as exc:
            row.update(error=type(exc).__name__, usage=getattr(exc, "usage", None))
            raise
        finally:
            with self.lock:
                self.active -= 1
                row.update(elapsed_us=(perf_counter_ns() - start) // 1000)
                self.record(row)

    def bill(self):
        known = [r["usage"] for r in self.calls if r.get("usage") is not None]
        pair = [sum(u[k] for u in known) for k in (0, 1)]
        missing = len(self.calls) - len(known)
        return dict(attempts=len(self.calls), known_pair=pair, unknown=missing, peak=self.peak,
                    total=None if missing or self.active else sum(pair))


def prepare(args, job, kit, stream):
    names = ["custom"] if args.input else args.case or ["brief"]
    need(not args.input or not args.case, "自备输入不能同时选择内置场景")
    need(not args.target or args.input, "自备目标需要自备输入")
    need(len(names) == len(set(names)), "场景不能重复")
    plans = {}
    for key in names:
        if args.input:
            source, truth = args.input, args.target
        else:
            need(key in job["BUNDLE"], "未知场景")
            source, truth = (HERE / f for f in job["BUNDLE"][key])
        scene = kit["read"](source)
        stream.validate(scene)
        for step in scene["steps"]:
            if step[1] == "once":
                need(re.fullmatch(r"只查一次来信 [^ ]{2,40}", step[2]), "请按单次查阅格式给出原词")
        target = kit["read"](truth) if truth else None
        if truth:
            kit["bind"](scene, target, stream.tag(scene))
        gate = stream.entrance(scene) if "linger" in args.routes else None
        plans[key] = (scene, target, gate)
    return plans


def compare(folder, row, client, job, grader, audit, scene=None, target=None, gate=None):
    """The target stays with the scorer. Save all returned data before checking it."""
    folder.mkdir()
    live, cap, route = client is not None, row["slots"], row["method"]
    source = None
    try:
        if live:
            source = Local(client, (folder / "calls.jsonl").open("x", encoding="utf-8", newline="\n"))
        if route == "warm":
            from eventlab.domain import Event
            from eventlab.model import Job
            warm = Job("chat", 0, (Event(0, "chat", "warm", 1, "只回复一个好字。"),))
            answer = source.observe(warm, None)
            save(folder / "reply.json", asdict(answer))
            need(answer.finish_reason == "stop" and answer.usage, "预热未完成或用量未知")
            row["complete"] = True
            return
        raw = job["run_one"](scene, route, cap, source, trace=live)
        row["receipts_sha256"] = save(folder / "receipts.json", raw)
        need((raw["input"], raw["wheel"], raw["method"], raw["slots"], raw["live"])
             == (row["input"], grader["WHEEL"], route, cap, live), "输入、安装件或实测条件不一致")
        if target is None:
            result = dict(audit=audit(raw, scene))
            if "failure" not in raw:
                grader["identity"](raw, scene, gate if route == "linger" else None)
        else:
            result = job["grade"](raw, scene, target, grader, audit)
        row["observed_sha256"] = save(folder / "observed.json", result)
        check = result["audit"]
        row.update(requests=len(raw["requests"]), failure=raw.get("failure"), errors=check["errors"],
                   failed_calls=check["failed_calls"], metrics=result.get("metrics"),
                   complete=bool(check["ok"] and check["same_speed"] and "failure" not in raw))
        if live:
            def calls(rows):
                return Counter((r["kind"], tuple(r.get("usage") or ()), r.get("error"), r.get("finish"))
                               for r in rows)
            need(not source.active and source.peak <= cap and calls(raw["requests"]) == calls(source.calls),
                 "调用账或并发核对失败")
            total = source.bill()["total"]
            need(total is not None and total == check["usage"]["total"] == check["provider_usage"]["total"],
                 "实测用量缺失或账目不一致")
    except BaseException as exc:
        row.update(complete=False, error=type(exc).__name__)
        raise
    finally:
        if source is not None:
            source.journal.close()
            row["billing"] = source.bill()
        save(folder / "status.json", row)


def run(args):
    need(__debug__ and sys.flags.isolated and sys.dont_write_bytecode and sys.flags.utf8_mode,
         "请用已安装版 Python -I -B -X utf8 运行，保留断言")
    need(Path(sys.prefix).resolve().parent == HERE.parent, "请用包根下已验装的虚拟环境")
    need(not any(p and p.as_posix().startswith("//") for p in (args.input, args.target, args.out)),
         "只使用本机路径")
    if args.live:
        need(args.port and 1 <= args.port <= 65535
             and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.:/-]{0,95}", args.model or "")
             and not re.search(r"(?i)(?:^|[./:_-])(?:cloud|remote)(?:$|[./:_-])|://|\.\.", args.model),
             "请指定本机已装的非远程模型全名和回环端口")
    else:
        need(args.model is None and args.port is None, "离线模式不接受模型或端口")
    need(args.out is None if args.dry else args.out and not args.out.exists() and args.out.parent.is_dir(),
         "核验无需输出，其他模式请指定现有父目录下的新目录")
    job, audit = library("joint.py", RUNNER), library("B/audit.py", AUDIT)["audit"]
    need(len(args.routes) == len(set(args.routes)) and set(args.routes) <= set(job["METHODS"]), "方案未知或重复")
    kit, stream, grader = job["portable"]()
    need(version("agent-event-lab") == "0.4.0.dev50", "请使用配套的 dev50 安装件")
    need(stream.WHEEL_SHA == grader["WHEEL"], "试用和评分的安装件不同")
    plans = prepare(args, job, kit, stream)
    caps = (1, 2) if args.slots == "both" else (int(args.slots),)
    order = [(c, name, route) for c in caps for name in plans
             for route in (args.routes if c == 1 else args.routes[::-1])]
    inputs = {k: dict(scene=stream.tag(s), target=stream.tag(t) if t is not None else None)
              for k, (s, t, _) in plans.items()}
    print(f"已核输入 {len(plans)} 组，计划 {len(order)} 路。", flush=True)
    if args.dry:
        print("仅离线核验，无投递、模型或新文件。")
        return 0
    args.out.mkdir()
    save(args.out / "plan.json", dict(live=args.live, model=args.model, port=args.port, options=OPTIONS,
         wheel=stream.WHEEL_SHA, runner=RUNNER, inputs=inputs, order=order, warmups=len(caps) if args.live else 0))
    for k, (s, t, _) in plans.items():
        save(args.out / (k + ".scene.json"), s)
        if t is not None:
            save(args.out / (k + ".target.json"), t)
    summary = dict(live=args.live, completed=False, runs=[])
    try:
        client = local_model(args.model, args.port) if args.live else None
        for cap in caps:
            if client is not None:
                warm = dict(slots=cap, method="warm")
                summary["runs"].append(warm)
                compare(args.out / f"c{cap}-warm", warm, client, job, grader, audit)
                print(f"并发 {cap}，独立预热用量 {warm['billing']['total']}。", flush=True)
            for c, key, route in order:
                if c != cap:
                    continue
                row = dict(slots=c, case=key, method=route, input=inputs[key]["scene"])
                summary["runs"].append(row)
                print(f"{key} · 并发 {c} · {route}", flush=True)
                compare(args.out / f"c{c}-{key}-{route}", row, client, job, grader, audit, *plans[key])
                m = row["metrics"]
                usage = row["billing"]["total"] if args.live else "模拟，未计量"
                print(f"请求 {row['requests']}，词元 {usage}。", "本路失败，见原件" if row["failure"] else
                      "未提供目标" if m is None else
                      f"漏收 {m['missed']}/{m['alerts']}，迟 {m['late']}，多扰 {m['extra']}，"
                      f"本人缺答 {m['no_answer']}/{m['owner']}，整路达标 {m['ok']}。", flush=True)
        summary["completed"] = True
    except BaseException as exc:
        summary["error"] = type(exc).__name__
        raise
    finally:
        if args.live:
            bills = [r["billing"] for r in summary["runs"] if "billing" in r]
            summary["recorded_including_warmups"] = dict(
                attempts=sum(b["attempts"] for b in bills), unknown=sum(b["unknown"] for b in bills),
                known_pair=[sum(b["known_pair"][i] for b in bills) for i in (0, 1)])
        save(args.out / "summary.json", summary)
    return int(any(not r["complete"] or (r.get("metrics") or {}).get("ok") is False for r in summary["runs"]))


def main():
    cli = argparse.ArgumentParser(allow_abbrev=False, description="使用配套安装件和合成场景逐路重放。默认只显示帮助。")
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry", action="store_true", help="仅核验安装、输入和选择，不写文件")
    mode.add_argument("--simulate", action="store_true", help="受控离线运行，无模型用量")
    mode.add_argument("--live", action="store_true", help="确认服务仅在本机推理，并允许发送合成输入")
    cli.add_argument("--model", help="本地 /v1/models 中的精确模型名")
    cli.add_argument("--port", type=int, help="已就绪服务的 127.0.0.1 端口")
    cli.add_argument("--case", nargs="+", help="brief quiet sound shadow new fresh radio novel，默认 brief")
    cli.add_argument("--input", "--scene", type=Path, help="自备合成场景 JSON")
    cli.add_argument("--target", type=Path, help="自备目标，省略则只审计不判任务成败")
    cli.add_argument("--routes", nargs="+", default=["focus", "direct"],
                     help="focus rule_first simple batch linger direct，默认 focus direct")
    cli.add_argument("--slots", choices=("1", "2", "both"), default="1")
    cli.add_argument("--out", type=Path, help="不存在的本机输出目录")
    if len(sys.argv) == 1:
        cli.print_help()
        return 0
    args = cli.parse_args()
    try:
        return run(args)
    except Exception as exc:
        print("未完成 ·", str(exc) if isinstance(exc, Invalid) else type(exc).__name__, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
