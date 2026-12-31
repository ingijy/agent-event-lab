"""6 场开发回归。四档均走本机模拟收件端，只读，按原始预期比较。"""
import sys
sys.dont_write_bytecode = True

import argparse
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import re
from runpy import run_path


HERE = Path(__file__).resolve().parent
VERSION = "0.4.0.dev48"
INPUT = "75b62ef3efe40ec6aa51877b1239ae6b4b6af6568d4e4a87420a0cf5bbf7c00f"
LABELS = "b935cd6b70a47e77603c1204ccb7422fd58f72eb6bb06c1240f76714b7a26688"
STATES = {"pass": "自动通过", "fail": "未达", "review": "待复核", "unverified": "证据不足"}


def checked(name, digest):
    data = (HERE / name).read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"{name} 摘要不符，请使用原包中的六场文件。")
    return data


def product(args):
    root = args.source or args.wheel
    if root:
        root = root.resolve(strict=True)
        sys.path.insert(0, str(root))
    from eventlab import replay, session

    for module in (replay, session):
        path = Path(module.__file__).resolve()
        if not (path.is_relative_to(root) if root else "site-packages" in path.parts):
            raise ValueError("没有从指定位置加载 eventlab。")
    if args.source:
        metadata = (root / "pyproject.toml").read_text(encoding="utf-8")
        found = re.search(r'(?m)^version\s*=\s*"([^"]+)"', metadata)
        current = found.group(1) if found else None
    else:
        current = version("agent-event-lab")
    if current != VERSION:
        raise ValueError(f"请使用 {VERSION} 的安装环境、wheel 或源码。")
    return session, replay, current


def run(api):
    data = checked("day.jsonl", INPUT)
    reader = run_path(str(HERE / "observe.py"))
    collected = []
    for method in ("rule_first", "focus"):
        for once in (False, True):
            actual, _, errors = reader["run"](data, "bound", method, once, api=api)
            if errors or actual["complete"] != 6:
                raise ValueError(f"{method} allow_once={once} 采集不全，未生成判定。")
            collected.append(reader["encoded"](actual))

    # All four runs are complete before the labels or judge are loaded.
    labels = checked("labels.json", LABELS)
    compare = run_path(str(HERE / "judge17.py"))["compare"]
    results = []
    for raw in collected:
        report = compare(data, labels, raw)
        cases = {}
        for case in report["cases"]:
            counts = case["totals"]
            cases[case["id"]] = [k for k in ("fail", "review", "unverified") if counts[k]] or ["pass"]
        results.append(dict(actual=json.loads(raw), report=report, case_outcomes=cases))
    return results


def ratio(counts):
    return f"{counts['pass']}/{sum(counts.values())}"


def contrast(case, other):
    """Show the one changed input, separately from what the receiver observed."""
    changed, = [a for a, b in zip(case["events"], other["events"], strict=True) if a != b]
    _, kind, account, key, seq, flag, *_ = changed
    if kind == "authority":
        meaning = "允许读取" if flag else "撤回读取授权"
    else:
        meaning = "直送本人" if flag else "普通来信"
    return f"{account}/{key} 第 {seq} 版，{meaning}"


def scope_of(settings):
    if len(settings) == 4:
        return ""
    if len(settings) == 2 and settings[0][1] == settings[1][1]:
        return "单查" + settings[0][1]
    return "、".join(m + "单查" + s for m, s in settings)


def details(result, i, name):
    case, row = result["report"]["cases"][i], result["actual"]["rows"][i]
    if case["id"] != name or row["id"] != name:
        raise ValueError("场次顺序不一致。")
    yield "整场", "、".join(STATES[k] for k in result["case_outcomes"][name])
    pushes = [n["text"] for n in row["notes"] if n["kind"] == "push"]
    yield "本人实收提醒", " / ".join(pushes) or "无"
    for step in case["steps"]:
        if "first_lookup" in step["effects"] or "later_lookup" in step["effects"]:
            label = "首问" if "first_lookup" in step["effects"] else "普通追问"
            reply = " / ".join(row["notes"][j-1]["text"] for j in step.get("receipt_indices", []))
            checks = [row["checks"][j-1] for j in step.get("check_indices", [])]
            count = sum(c[4] == "read" and c[5] for c in checks)
            yield label, f"{reply or '未见答复'}  读取获准 {count} 次，{STATES[step['verdict']]}"


def show(results):
    print(f"6 场开发回归 · {VERSION} · 本人模拟收件端 · 合成时钟 · 无模型调用")
    print("已用于调试。四档重复同一组消息，开关只决定能否单查，预期保持不变。")
    print("rule_first 优先送达，focus 减少打扰。单查默认关闭。")
    for result in results:
        report, cases = result["report"], result["case_outcomes"]
        obs, action = report["observation"], report["by_action"]
        passed = sum(v == ["pass"] for v in cases.values())
        print(f"\n{obs['method']}  单查{'开' if obs['allow_once'] else '关'}  整场自动通过 {passed}/{len(cases)}"
              f"  步骤 {ratio(report['totals'])}  待复核 {report['totals']['review']} 步")
        print(f"  应送且核实 {ratio(action['push'])}  多响 {report['observed']['extra_pushes']} 次"
              f"  应读原文且核实 {ratio(action['body'])}  未达 {report['totals']['fail']} 步")

    print("\n以下各行合并四档中相同的结果。未注明档位的行适用于四档。")
    print("每组两场只改一项。A 改撤权账号，B 改是否直送本人，C 改是否重新授权。")
    inputs = [json.loads(line) for line in checked("day.jsonl", INPUT).splitlines() if line.strip()]
    for i, case in enumerate(inputs):
        other, = [item for item in inputs if item["pair"] == case["pair"] and item != case]
        if i % 2 == 0:
            print(f"\n{case['pair'].upper()}  本人说“{next(e[2] for e in case['events'] if e[1] == 'owner')}”")
            for step in results[0]["report"]["cases"][i]["steps"]:
                if "first_lookup" in step["effects"] or "later_lookup" in step["effects"]:
                    print("   " + case["events"][step["i"] - 1][2])
        print(f"\n{case['id']}  {contrast(case, other)}")
        groups = {}
        for result in results:
            method = result["actual"]["method"]
            once = "开" if result["actual"]["allow_once"] else "关"
            for label, value in details(result, i, case["id"]):
                groups.setdefault(label, {}).setdefault(value, []).append((method, once))
        for label, variants in groups.items():
            for value, settings in variants.items():
                scope = scope_of(settings)
                print("  " + label + (f"（{scope}）" if scope else "") + "  " + value)
    print("\n判读只看各步时间窗内的实收与核验。追问拒读措辞若不在规则内，须人工核对有无透露内容。")
    print("读取获准次数只统计 read 核验。零次不能证明没有披露。整场须每步都通过，详见 --json。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--wheel", type=Path, help="直接加载指定的本地 .whl，省略则使用已安装包")
    group.add_argument("--source", type=Path, nargs="?", const=HERE.parent / "source",
                       help="源码根目录，默认使用包内同级 source")
    parser.add_argument("--json", action="store_true", help="四档实收与逐步判读，输出至标准输出")
    args = parser.parse_args()
    if not sys.flags.isolated or not __debug__:
        parser.error("请用 python -I -B -X utf8 运行，不加 -O。")
    try:
        results = run(product(args))
        if args.json:
            print(json.dumps(results, ensure_ascii=False, allow_nan=False, indent=2))
        else:
            show(results)
    except (ImportError, OSError, ValueError, KeyError, TypeError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "请核对包内文件、运行环境与参数。"
        parser.error(reason)


if __name__ == "__main__":
    main()
