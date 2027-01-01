"""Check the fixed plan, run one opt-in loopback shift, or audit one saved log."""
import argparse
from collections import Counter
from hashlib import sha256
from importlib import metadata, util
import json
from pathlib import Path
import re
import sys


def engine():
    # -I omits the script directory. Load this sibling, never a module from a log.
    source = Path(__file__).resolve().with_name("streaming.py")
    if source.is_symlink() or not source.is_file():
        raise ValueError("请使用同目录随包的 streaming.py")
    spec = util.spec_from_file_location("_pressure_streaming", source)
    stream = util.module_from_spec(spec)
    spec.loader.exec_module(stream)
    return stream


def encoded(obj):
    return (json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode()


def read_log(path):
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError("原件有重复字段")
        return data

    def invalid(value):
        raise ValueError(f"原件含非法数字 {value}")

    raw = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique, parse_constant=invalid)
    if type(raw) is not dict or raw.get("version") != 2:
        raise ValueError("需要本版 version=2 原始记录，不能用报告或旧版记录代替")
    return raw


def check(stream):
    rows = stream._plan()
    counts = Counter(row[1] for row in rows)
    owners = [(r[0], r[3]) for r in rows if r[1] == "owner"]
    times = (2250, 5850, 9450, 13050)
    if (stream.DURATION != 14500 or stream.TIMES != times or stream.MAX_CALLS != 8
            or counts != dict(device=484, office=81, local=53, owner=12, group=16)
            or owners != [(t + delta, 3 * i + j) for i, t in enumerate(times)
                          for j, delta in enumerate((-9, 0, 26), 1)]
            or rows != sorted(rows, key=lambda r: r[0])
            or not all(len(r) == 6 and 0 <= r[0] < stream.DURATION for r in rows)):
        raise ValueError("计划、来源数或本人输入时点不符")
    return dict(duration_ms=stream.DURATION, questions_ms=times, planned=len(rows),
                external=len(rows) - len(owners), sources=dict(counts), max_calls=stream.MAX_CALLS,
                plan_sha256=sha256(encoded(rows)).hexdigest())


def measure(stream, args, plan):
    from eventlab.model import LocalModel

    version = metadata.version("agent-event-lab")
    if version != "0.4.0.dev51":
        raise ValueError("请使用已安装随包 0.4.0.dev51 的解释器")
    options = dict(structured=True, cancel_replaced=False, timeout=30, max_tokens=256)
    client = LocalModel(args.model, args.port, **options)

    class Local:
        real = True

        @staticmethod
        def observe(job, on_content):
            return client(job, on_content=on_content)

    # Acquire the output before starting work. Save the evidence before computing any score.
    with args.live.open("xb") as dest:
        try:
            raw = stream.run(Local(), args.slots)
            raw["environment"] = dict(package=version, model=args.model, port=args.port,
                                      plan_sha256=plan["plan_sha256"], **options)
            content = encoded(raw)
        except (Exception, KeyboardInterrupt) as exc:
            dest.write(encoded(dict(incomplete=True, error=type(exc).__name__)))
            raise
        dest.write(content)
    return read_log(args.live)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="仅核对合成计划")
    action.add_argument("--audit", type=Path, metavar="RAW", help="仅复算一份原件")
    action.add_argument("--live", type=Path, metavar="NEW_RAW", help="运行一场并新建原件")
    parser.add_argument("--model", help="已就绪的本机模型名")
    parser.add_argument("--port", type=int, help="127.0.0.1 上已就绪的端口")
    parser.add_argument("--slots", type=int, choices=(1, 2))
    parser.add_argument("--report", type=Path, metavar="NEW_REPORT", help="另存一份新报告")
    args = parser.parse_args()
    if args.live:
        if (not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.:/-]{0,95}", args.model or "")
                or not args.port or not 1 <= args.port <= 65535 or args.slots is None):
            parser.error("实测需明确提供 --model、--port 和 --slots 1 或 2")
        if not sys.flags.isolated:
            parser.error("请用 python -I -B -X utf8 从已安装环境运行实测")
    elif any(x is not None for x in (args.model, args.port, args.slots)):
        parser.error("离线操作不接受模型、端口或并发参数")
    outputs = [p for p in (args.live, args.report) if p is not None]
    if (len({p.resolve() for p in outputs}) != len(outputs)
            or any(p.exists() or p.is_symlink() or not p.parent.is_dir() for p in outputs)):
        parser.error("原件和报告各需不同的新文件名，父目录须已存在")

    stream = engine()
    plan = check(stream)
    if args.check:
        report = plan
    else:
        log = measure(stream, args, plan) if args.live else read_log(args.audit)
        report = stream.audit(log)
        report.update(live=log.get("live"), slots=log.get("slots"))
    if args.report:
        with args.report.open("xb") as dest:
            dest.write(encoded(report))
    if args.report and report.get("windows"):
        brief = {k: report[k] for k in ("live", "slots", "issues", "questions", "observed_inside_digest",
                                        "observed_inside_stream", "live_questions_during_digest",
                                        "live_questions_inside_stream")}
        brief.update({k: len(report[k]) for k in ("missed", "late", "unexpected")})
        brief.update(token_pair=report["model"]["token_pair"],
                     model_pick=[r["model_pick"] for r in report["windows"]],
                     suggested_position=[r["suggested_position"] for r in report["windows"]])
    else:
        brief = report
    print(json.dumps(brief, ensure_ascii=False, allow_nan=False, indent=2))
    return int(any(report.get(k) for k in ("issues", "missed", "late", "unexpected")))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, ImportError, RuntimeError, RecursionError) as exc:
        raise SystemExit(f"未完成 · {type(exc).__name__} · {exc}") from None
