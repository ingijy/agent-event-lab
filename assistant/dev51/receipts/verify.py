"""Compare installed SDK output with delivered messages. Score only after capture."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys


ROOT = Path(__file__).resolve().parent
INDEX = "76c782a4a5318369f45678a80d6a56e7ffc4888fae76b33717d5343e58f9af9a"


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def read(p):
    return json.loads(p.read_bytes())


def need(ok, message):
    if not ok:
        raise ValueError(message)


def module(name):
    return runpy.run_path(str(ROOT / name))


def check_install():
    need(sys.flags.isolated and sys.dont_write_bytecode and __debug__, "请用 -I -B -X utf8，保留断言")
    index = ROOT / "index.json"
    need(digest(index) == INDEX, "index")
    pins = read(index)
    for name, value in pins["index"].items():
        path = ROOT / name
        need(path.resolve() == path and digest(path) == value, name)
    kit = ROOT.parent
    need(digest(kit / "agent_event_lab-0.4.0.dev51-py3-none-any.whl")
         == pins["installed"] == pins["history"]["dev51"], "wheel")
    runpy.run_path(str(kit / "验安装.py"))["verify_install"]()


def demonstrate(story):
    folder = ROOT / "stories"
    app = module("obligations.py")
    options = {s["id"]: s for s in app["history"](folder / "stories.json")}
    if story not in options:
        raise SystemExit("请选择 " + "、".join(options))
    steps = options[story]["steps"]
    # Feed only source data to the SDK. No keys or reference messages.
    observed = [app["through_sdk"](steps, route) for route in ("notify", "refresh")]
    need(observed[0] == observed[1] == read(folder / "dev51/notify.json")["receipts"][story], story)
    print(f"{story} · 左侧是合成来源，右侧仅显示本人实际收到的内容。两种入口相同。")
    for number, step in enumerate(steps):
        moment = number * app["SPACING"]
        shown = [r["text"] for r in observed[0] if moment <= r["written"] < moment + app["SPACING"]]
        state = {"done": "已办", "active": "进行中", "unverified": "未核实", "cancelled": "已取消"}[step["state"]]
        who = {"me": "本人", None: "待核"}.get(step["assignee"], "他人")
        granted = "、".join(label for key, label in
                           (("read", "可查"), ("push", "可推送"), ("invalidate", "可更正")) if step[key]) or "无"
        print(f"{number + 1}  {state} / {who} / {granted}    →    " + ("  ".join(shown) or "安静"))
    print("本次只测一个事项。来源明确提供经办人、进度和各项许可，没有从正文猜责任人。")


def histories():
    collect = module("obligations.py")["collect"]
    grade = module("score_history.py")["evaluate"]
    folder = ROOT / "stories"
    src, keys = folder / "stories.json", folder / "keys.json"
    for version in ("dev50", "dev51-first", "dev51", "table"):
        copy = None
        for route in (("table",) if version == "table" else ("notify", "refresh")):
            raw = read(folder / version / (route + ".json"))
            need(raw["route"] == route, route)
            if version in ("dev51", "table"):
                need(collect(src, route) == raw, (route, version, "实收变化"))
            current = grade(src, keys, raw)
            need(current == read(folder / version / (route + ".grade.json")), (route, version, "计分"))
            if copy is not None:
                need(copy == (raw["receipts"], current), ("两种入口不一致", version))
            copy = (raw["receipts"], current)
        s = current["totals"]
        print(f"{version} · 全段完成 {s['complete']}/{s['histories']}，逐步 {s['ok_steps']}/{s['steps']}。")
    old = ROOT / "regression"
    for route, record in read(old / "dev51.json").items():
        observed = collect(old / "stories.json", route)
        need(observed == record["raw"], ("旧题", route))
        need(grade(old / "stories.json", old / "keys.json", observed) == record["scored"], "旧题计分")


def settings():
    folder = ROOT / "settings"
    observer = module("settings/observe.py")
    for variant in ("dev50-standard", "dev51-standard", "dev51-opt"):
        for mode in ("once", "selected"):
            totals = []
            for x in "ab":
                src = folder / (x + ".json")
                raw = read(folder / variant / (x + "-" + mode + ".json"))
                submitted = mode == "selected"
                extra = variant.endswith("-opt")
                observed = raw["raw"]
                need(observed["choose"] == submitted and observed["warning_choices"] == extra, "设置")
                if variant.startswith("dev51-"):
                    actual = observer["observe"](src, submitted, extra)
                    need(actual == observed, ("设备", variant, x, mode))
                score = observer["analyze"](src, observed)
                need(json.loads(json.dumps(score)) == raw["score"], ("设备计分", variant, x, mode))
                totals.append(score)
            ok = sum(s["actions_done"][0] for s in totals)
            follow = sum(s["extra"] for s in totals)
            miss = sum(len(s["wrong_offers"]) for s in totals)
            protected = sum(s["warnings"]["base_received"] for s in totals)
            print(f"{variant} · {mode}，办成 {ok}/24，追加 {follow} 句，无合适选项的菜单 {miss} 次，原告警 {protected}/96。")


def main():
    parser = argparse.ArgumentParser(description="在同一个安装件上重做提醒、改派、撤权后恢复和设备对话。")
    parser.add_argument("--show", metavar="编号", help="逐步看一段实收，例如 C7A04 或 C7B03")
    parser.add_argument("--matrix", action="store_true", help="加跑 625 组短序列回归")
    args = parser.parse_args()
    check_install()
    if args.show:
        demonstrate(args.show)
        return
    histories()
    settings()
    if args.matrix:
        rebuilt = module("matrix.py")["check"](ROOT)
        need(rebuilt == read(ROOT / "regression/matrix.json"), "短序列重演")
        print("短序列回归 625 组与所附原件相符。")
    print("责任变更和本人操作实收复核完成。只运行当前安装件和简单表，旧包与首包按原件复算。")


if __name__ == "__main__":
    main()
