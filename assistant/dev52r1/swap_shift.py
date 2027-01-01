"""在同一个安装件里换掉整班合成消息。仅供本人编写的本机练习。"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from runpy import run_path
import sys

from eventlab import replay
from eventlab.owner import user_turn

HERE = Path(__file__).resolve().parent
parse = run_path(str(HERE / "shift_input.py"))["parse"]
run = run_path(str(HERE / "shift.py"))["run"]
FORMAT = "shift-receipts/1"
LIMIT = 2_000_000


def need(test, why):
    if not test:
        raise ValueError(why)


def local(name):
    need(str(name) and not str(name).replace("\\", "/").startswith("//"), "请用本机路径")
    p = Path(os.path.abspath(name))
    need(p.resolve() == p and not p.is_symlink(), "请使用无链接的本机路径")
    return p


def read(path, limit=LIMIT):
    path = local(path)
    need(path.is_file(), "须为本机普通文件")
    with path.open("rb") as f:
        data = f.read(limit + 1)
    need(0 < len(data) <= limit, "文件为空或超过大小上限")
    return data


def scenes(raw):
    cases = parse(raw)
    # No scene may start until the entire synthetic owner stream passes validation.
    for case in cases:
        for pos, action in enumerate(case["events"], 1):
            if action[1] == "本人":
                try:
                    user_turn(action[2])
                except ValueError as exc:
                    raise ValueError(f"{case['id']} 第 {pos} 条本人输入不可用。{exc}") from None
    return cases


def bind(case, rows, info):
    """Check routing and consumed order against this actual script, not just its count."""
    events = case["events"]
    need(len(events)+1 == len(rows) and rows[0].get("operation") == "open"
         and rows[0].get("key") == "paper", "设备接入或总数不同")
    # The page checker completes asynchronously. Only its start has a scripted step.
    checks = [e for e in events if e[1] == "校验"]
    actual = [r for r in rows if r["source"] == "process"]
    need(len(actual) == len(checks), "页数校验缺失或重复")
    if checks:
        step, _, valid = checks[0]
        need(actual[0]["at"] >= step*200 and actual[0]["code"] == (0 if valid else 23),
             "校验发生在请求之前或校验结果不同")
    expected = (e for e in events if e[1] != "校验")
    actual = ((i, row) for i, row in enumerate(rows[1:], 2) if row["source"] != "process")
    routes, recipients, seq, controls = {}, [], 0, set(info["meters"]["owner_controls"])
    for (step, role, *args), (i, row) in zip(expected, actual, strict=True):
        need(row["at"] >= step*200, f"第 {i} 条提前受理")
        if role == "本人":
            seq += 1
            source, text = user_turn(args[0])
            want = ("control" if i in controls else source, "manual", seq, text)
        elif role == "信":
            key, revision, direct, text = args
            tag = routes.setdefault(key, "m" + str(len(routes)+1))
            recipients.append([i, direct])
            want = ("inbox", tag, revision, text)
        elif role == "群":
            want = ("group", *args)
        elif role == "纸":
            need(row["operation"] == "sample", "未收到相纸采样")
            want = ("device", "paper", *args)
        else:
            need(role == "图", "未知行")
            want = ("screen", "gate", 8, "南门")
        need(want == (row["source"], row["key"], row["seq"], row["value"]),
             f"第 {i} 条的来源、版本或内容有误")
    need(info.get("recipients", []) == recipients, "直送范围不同")


def entry(path, n, case, raw_digest, flag, method, slots, expected):
    """Verify native evidence before returning any result to the summary."""
    context = dict(format=FORMAT, input=raw_digest, pos=n, source=case)
    detail = replay.read_record(local(path/"context.json"), 1_000_000)
    need(replay.canonical(context) == replay.canonical(detail), "剧本或原始顺序不同")
    body = read(path/"events.jsonl")
    info = replay.read_record(local(path/"observed.json"), 64_000_000)
    result, digest = replay.check(path, expected)
    need(digest == expected and result["calls"] == 0 and info["install"] == replay.VERSION
         and info["method"] == method and info["allow_once"] is flag and info["slots"] == slots,
         "摘要、安装版本、开关、并发或方法不符")
    bind(case, [json.loads(line) for line in body.splitlines()], info)
    return dict(id=case["id"], number=n, digest=digest, received=result["received"],
                answers=result["answers"], alerts=result["alerts"], unanswered=result["unanswered"])


def verify(directory, expected):
    dest = local(directory)
    need(re.fullmatch("[0-9a-f]{64}", expected or ""), "须提供另存的 64 位摘要")
    packed = read(dest/"results.json", 100_000)
    need(sha256(packed).hexdigest()==expected, "本次复核摘要不同")
    data = json.loads(packed)
    need(data["format"] == FORMAT and data["install"] == replay.VERSION, "汇总版本不同")
    source = read(dest/"input.jsonl")
    cases = scenes(source)
    key = sha256(source).hexdigest()
    need(key == data["input"] and len(cases)==len(data["rows"]), "原始文件或场次数不同")
    for n, (case, row) in enumerate(zip(cases, data["rows"], strict=True), 1):
        path = dest / f"case-{n:03d}"
        check = entry(local(path), n, case, key, data["allow_once"], data["method"],
                      data["slots"], row["digest"])
        need(replay.canonical(check) == replay.canonical(row), "汇总与实收不符")
    return data


def capture(src, dest, *, allow_once=False, method="rule_first", slots=1):
    need(type(allow_once) is bool and method in ("rule_first","focus")
         and type(slots) is int and slots in (1,2), "选项无效")
    source = read(src)
    cases = scenes(source)
    dest = local(dest)
    need(dest.parent.is_dir() and not dest.exists(), "只写到已有本机父目录下的新目录")
    key = sha256(source).hexdigest()
    rows = []
    dest.mkdir()
    with (dest / "input.jsonl").open("xb") as f:
        f.write(source)
    for n, case in enumerate(cases, 1):
        print(f"第 {n} 场 · {case['id']}", flush=True)
        session, result = run(scene=case["events"], capture=True, allow_once=allow_once,
                              method=method, slots=slots)
        path = dest / f"case-{n:03d}"
        stamp = replay.save(session, path, detail=dict(format=FORMAT, input=key, pos=n, source=case))
        row = entry(path, n, case, key, allow_once, method, slots, stamp)
        need(row["received"] == result["received"], "记录不完整")
        rows.append(row)
    info = dict(format=FORMAT, install=replay.VERSION, input=key, method=method, slots=slots,
                allow_once=allow_once, rows=rows)
    packed = (json.dumps(info,ensure_ascii=False,indent=2)+"\n").encode("utf8")
    with (dest/"results.json").open("xb") as f:
        f.write(packed)
    return info, sha256(packed).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--run", nargs=2, metavar=("输入文件","新目录"))
    group.add_argument("--verify", nargs=2, metavar=("结果目录","摘要"))
    parser.add_argument("--allow-once", action="store_true")
    parser.add_argument("--method", choices=("rule_first","focus"))
    parser.add_argument("--slots", type=int, choices=(1,2))
    args = parser.parse_args()
    if args.verify:
        if args.allow_once or args.method or args.slots:
            parser.error("复核时沿用原方法、并发和单查开关")
        report = verify(*args.verify)
        print("已核对原输入、原生回放和实收汇总。")
    else:
        print("合成练习。含本人指令，全部原文都会落盘，包括静默邮件。务必只用自编虚构内容。",flush=True)
        report, digest = capture(*args.run, allow_once=args.allow_once,
                                 method=args.method or "rule_first", slots=args.slots or 1)
        print(f"请另存此次摘要 {digest}")
    for row in report["rows"]:
        print(f"{row['id']} · 受理 {row['received']} 条（含接入），提醒 {row['alerts']} 次，"
              f"答复 {row['answers']} 次，普通提问未答 {row['unanswered']} 次。")
    print("固定程序验页，日历图用缓存识别，其他信号均为合成。模型请求 0。结果一致不表示业务答对。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError) as exc:
        sys.exit(f"尚未完成，请保留已生成的结果。{exc}")
