"""Rebuild current SDK records and regrade the frozen comparison groups."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys


ROOT = Path(__file__).resolve().parent
ROUTES = ("notify", "refresh")


def need(ok, why):
    if not ok:
        raise ValueError(why)


def read(name):
    return json.loads((ROOT / name).read_bytes())


def plain(data):
    return json.loads(json.dumps(data, allow_nan=False))


def module(name):
    return runpy.run_path(str(ROOT / name))


def check_install(plan):
    need(sys.flags.isolated and sys.dont_write_bytecode and __debug__, "请用 -I -B -X utf8，保留断言")
    kit = ROOT.parent
    wheel = plan["wheel"]
    need(wheel == f'agent_event_lab-0.4.0.{plan["current"]}-py3-none-any.whl'
         and plan["installed"] == plan["history"][plan["current"]], "安装件名称或版本")
    for name, digest in ((wheel, plan["installed"]), ("验安装.py", plan["installer"])):
        path = kit / name
        need(path.resolve() == path and sha256(path.read_bytes()).hexdigest() == digest, name)
    runpy.run_path(str(kit / "验安装.py"))["verify_install"]()


def sample(plan, *, matrix):
    current = plan["current"]
    outputs, summary = {}, {}
    capture = module("obligations.py")["collect"]
    grade = module("score_history.py")["evaluate"]
    folder = ROOT / "stories"
    source, keys = folder / "stories.json", folder / "keys.json"
    for edition in (*plan["editions"], "table"):
        pair = []
        for route in (("table",) if edition == "table" else ROUTES):
            base = f"stories/{edition}/{route}"
            if edition == current:
                raw = outputs[base + ".json"] = capture(source, route)
            else:
                raw = read(base + ".json")
                if edition == "table":
                    need(raw == capture(source, route), "简单表实收")
            need(raw["route"] == route and raw["spacing"] == 220, base)
            scored = grade(source, keys, raw)
            if edition == current:
                outputs[base + ".grade.json"] = scored
            else:
                need(scored == read(base + ".grade.json"), base + " 历史计分")
            pair.append((raw["receipts"], scored))
        need(pair[0] == pair[-1], (edition, "两种入口不一致"))
        totals = pair[0][1]["totals"]
        need((totals["histories"], totals["steps"]) == (12, 73), edition)
        summary[edition] = totals

    folder = ROOT / "regression"
    source, keys = folder / "stories.json", folder / "keys.json"
    for edition in plan["regressions"]:
        path = f"regression/{edition}.json"
        records = {} if edition == current else read(path)
        for route in ROUTES:
            raw = capture(source, route) if edition == current else records[route]["raw"]
            need(raw["route"] == route and raw["spacing"] == 220, (path, route))
            scored = grade(source, keys, raw)
            if edition == current:
                records[route] = dict(raw=raw, scored=scored)
            else:
                need(records[route]["scored"] == scored, (path, route, "计分"))
        need(set(records) == set(ROUTES) and records["notify"]["scored"] == records["refresh"]["scored"]
             and records["notify"]["raw"]["receipts"] == records["refresh"]["raw"]["receipts"], path)
        if edition == current:
            outputs[path] = records
        totals = records["notify"]["scored"]["totals"]
        need((totals["histories"], totals["steps"]) == (12, 61), path)
        summary["regression/" + edition] = totals

    settings = module("settings/observe.py")
    for variant in plan["variants"]:
        more = variant.endswith("-opt")
        live = variant in (current + "-standard", current + "-opt")
        for mode in ("once", "selected"):
            choose = mode == "selected"
            scores = []
            for batch in "ab":
                src = ROOT / "settings" / (batch + ".json")
                path = f"settings/{variant}/{batch}-{mode}.json"
                if live:
                    raw = settings["observe"](src, choose, more)
                else:
                    archived = read(path)
                    raw = archived["raw"]
                need(raw["choose"] is choose and raw["warning_choices"] is more, path)
                score = plain(settings["analyze"](src, raw))
                if live:
                    outputs[path] = dict(raw=raw, score=score)
                else:
                    need(score == archived["score"], path + " 历史计分")
                scores.append(score)
            result = dict(done=sum(s["actions_done"][0] for s in scores),
                          actions=sum(s["actions_done"][1] for s in scores),
                          quiet=sum(s["no_change"][0] for s in scores),
                          unchanged=sum(s["no_change"][1] for s in scores),
                          extra=sum(s["extra"] for s in scores),
                          missed=sum(len(s["wrong_offers"]) for s in scores),
                          base=sum(s["warnings"]["base_received"] for s in scores),
                          due=sum(s["warnings"]["base_due"] for s in scores))
            need((result["actions"], result["unchanged"], result["due"]) == (24, 24, 96), variant)
            summary[variant + "/" + mode] = result
    if matrix:
        record = module("matrix.py")["check"](ROOT)
        prior = read(f'regression/matrix-{plan["previous"]}.json')
        totals = record["totals"]
        need(record["input"] == prior["input"] and (totals["histories"], totals["steps"]) == (625, 2500),
             "短序列输入")
        outputs["regression/matrix.json"] = record
        summary["matrix"] = totals
    return outputs, summary


def demonstrate(current, name, rebuilt):
    api = module("obligations.py")
    stories = {s["id"]: s["steps"] for s in api["history"](ROOT / "stories/stories.json")}
    if name not in stories:
        raise SystemExit("请选择 " + "、".join(stories))
    steps = stories[name]
    observed = []
    for route in ROUTES:
        path = f"stories/{current}/{route}.json"
        actual = (rebuilt[path]["receipts"][name] if rebuilt is not None
                  else api["through_sdk"](steps, route))
        need(actual == read(path)["receipts"][name], path)
        observed.append(actual)
    need(observed[0] == observed[1], name)
    print(f"{name} · 左侧是合成来源，右侧是本人实际收到的内容。两种入口相同。")
    for i, step in enumerate(steps):
        shown = [r["text"] for r in observed[0] if r["written"] // api["SPACING"] == i]
        state = {"done": "已办", "active": "进行中", "unverified": "未核实", "cancelled": "已取消"}[step["state"]]
        who = {"me": "本人", None: "待核"}.get(step["assignee"], "他人")
        grants = "、".join(label for key, label in (("read", "可查"), ("push", "可推送"),
                           ("invalidate", "可更正")) if step[key]) or "无"
        print(f"{i + 1}  {state} / {who} / {grants}    →    " + ("  ".join(shown) or "安静"))
    print("每段只测一个事项。来源明确提供经办人、进度和许可。")


def main(plan):
    parser = argparse.ArgumentParser(description="复核本版实际收件，按同一判据重算历史对照。")
    parser.add_argument("--show", metavar="编号", help="逐步看一段实收，例如 C7A04 或 C7B03")
    parser.add_argument("--matrix", action="store_true", help="完整复核并加跑 625 组短序列")
    args = parser.parse_args()
    check_install(plan)
    if args.show and not args.matrix:
        demonstrate(plan["current"], args.show, None)
        return
    rebuilt, summary = sample(plan, matrix=args.matrix)
    for path, data in rebuilt.items():
        need(plain(data) == read(path), (path, "本版实收或计分变化"))
    if args.show:
        demonstrate(plan["current"], args.show, rebuilt)
    for name, s in summary.items():
        if "histories" in s:
            print(f"{name} · 全段完成 {s.get('complete', 0)}/{s['histories']}，逐步 {s.get('ok_steps', 0)}/{s['steps']}。")
        else:
            print(f"{name} · 办成 {s['done']}/{s['actions']}，追加 {s['extra']} 句，无合适选项的菜单 {s['missed']} 次，"
                  f"保留现状 {s['quiet']}/{s['unchanged']}，原告警 {s['base']}/{s['due']}。")
    if args.matrix:
        print("短序列回归 625 组与所附原件相符。")
    print("责任变更和本人操作实收复核完成。只运行当前安装件和简单表，历史版本按原件复算。")
