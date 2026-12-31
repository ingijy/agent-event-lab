"""Verify the offline receipt table. --repeat uses only the installed, local resolver."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
from queue import Queue
import argparse
import json
import runpy
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PIN = "0b815b369107461ad1b4d65072e1d9b19eac1130b9e3933965d52ea499dc49e6"
WHEEL = "e3dc43b80d4bb4d851a4165ab50c30e923989e72b4b1181c212d0a2ea0fa5014"
ADAPTER = "91f0ccf0f52c8d6c91d94a220de3ab0b8ebefed09cadaf8221ca8aa8c093e4c3"


def check(ok, why):
    if not ok:
        raise ValueError(why)


def read(file, digest):
    b = file.read_bytes()
    check(sha256(b).hexdigest() == digest, f"{file.name} 摘要不同")
    return json.loads(b)


def replay(kit, cases, route, expected):
    from eventlab.topics import FocusSession, FocusOwner
    desk = runpy.run_path(str(kit))
    source = desk["load"](HERE / "signals.json")
    hub, rows = desk["connect"](source, public_rules=("scale", "oxygen", "labels"))
    queue = Queue()

    def receive(note):
        if note.kind != "chat":
            queue.put(note)
        return True

    app = FocusSession(hub, receiver=receive, work="local", window=65, track_mail=True, urgent_on_ready=True, status_sources=tuple(hub.feeds),
                       readings=source["readings"], topic_gate=rows.gate, slots=1, on_chat_limit="report")
    owner = FocusOwner(hub)
    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(app.run, max_calls=0)
        try:
            desk["feed"](hub, rows, source["batches"][0], route)
            # The first push provides the previous-item shortcut in later
            # menus. Wait for its real receipt instead of sleeping or racing it.
            first = queue.get(timeout=5)
            check(first.kind == "push" and first.reference == "R1" and
                  first.text == "事项 R1 · " + source["batches"][0][-1]["row"]["text"],
                  "缺少第一批的交接通知")
            for i, item in enumerate(cases, 1):
                owner.submit(i, item["text"])
                note = queue.get(timeout=5)
                check(note.origin == ("manual", i), f"{route} 回送题号变化 {i}")
                check([note.label + "  " + note.text] == expected[i-1]["visible"],
                      f"{route} 实收有变 {item['id']}，请保留并重新判定")
        finally:
            hub.close()
        summary = task.result(timeout=8)
        check(not summary["calls"] and queue.empty(), "未预期的调用或写出")


def metrics(records):
    totals = {}
    for part, n in (("all", 20), ("latest", 10), ("ambiguous", 3), ("other", 7)):
        results = Counter(x["result"] for x in records if part == "all" or x["request"] == part)
        check(sum(results.values()) == n and set(results) <= set("SCDIU"), "分组或判据不符")
        totals[part] = dict(n=n, **{key: results[key] for key in "SCDIU"})
    return totals


def main():
    arg = argparse.ArgumentParser(description="复核已见的同一批问法，显示真实写出和每题工程标注。")
    arg.add_argument("--repeat", action="store_true", help="在已安装环境复现两条本地开发接口")
    arg.add_argument("--show", help="显示问题、预期与实收")
    opt = arg.parse_args()
    check(sys.flags.isolated and sys.dont_write_bytecode and __debug__, "请用 -I -B 运行")
    doc = read(HERE/"language.json", PIN)
    check(doc["wheel"] == WHEEL and doc["adapter"] == ADAPTER, "测量件身份不符")
    wheel = ROOT/"agent_event_lab-0.4.0.dev40-py3-none-any.whl"
    check(sha256(wheel.read_bytes()).hexdigest() == WHEEL, "安装件不同")
    check(sha256((ROOT/"framework/desk.py").read_bytes()).hexdigest() == ADAPTER, "来源工具不同")
    read(HERE/"signals.json", doc["inputs"]["data.json"])
    cases, groups, rubric = doc["cases"], doc["results"], doc["rubric"]["items"]
    keys = [x["id"] for x in cases]
    check(keys == [f"q{i:02}" for i in range(1, 21)] == [x["id"] for x in rubric], "题目不完整")
    if opt.show and opt.show not in keys:
        arg.error("请选择 " + ", ".join(keys))
    routes = ("notify", "refresh")
    names = {f"sdk40-local-{r}-off": ("local", r, "off") for r in routes}
    names.update({f"desk40-{r}": ("local", r, "off") for r in routes})
    names.update({f"sdk40-suggest-notify-{s}": ("suggest", "notify", s) for s in ("live8", "live3")})
    check(groups.keys() == names.keys() and doc["public_rules"] == ["scale", "oxygen", "labels"], "入口或公开范围不符")
    local = None
    unknown = 0
    for name, group in groups.items():
        records = group["records"]
        mode, route, setting = names[name]
        check((group["mode"], group["route"], group["setting"]) == (mode, route, setting), "通路标记有误")
        check([x["id"] for x in records] == keys and [x["question"] for x in records] == [x["text"] for x in cases],
              "顺序或提问变化")
        for r, goal in zip(records, rubric):
            check(r["request"] == goal["group"] and r["expected"] == goal["expect"] and r["basis"], "预期或依据缺失")
            check(isinstance(r["visible"], list) and (r["visible"] or r["result"] in ("U", "I")),
                  "缺少收件依据")
            check(r["result"] != "C" or goal["intent"] in ("value", "line", "mail", "bound"), "澄清类别不适用")
        check(group["totals"] == metrics(records), "分项计数有误")
        if mode == "local":
            actual = [r["visible"] for r in records]
            if local is None:
                local = actual
            check(actual == local and not group["calls"], "本地入口间收件不一致或有调用")
        else:
            bill = group["calls"]
            pairs = [x["usage"] for x in group["requests"]]
            check(len(pairs) == bill["calls"] and bill["unknown"] == 0 and
                  all(len(p) == 2 and all(type(v) is int and v >= 0 for v in p) for p in pairs) and
                  sum(pairs[0]) == bill["warm"] and sum(map(sum, pairs[1:])) == bill["work"] and
                  sum(map(sum, pairs)) == bill["known"] == bill["tokens"], "研发用量有误")
        c = group["totals"]["all"]
        unknown += c["U"]
        print(f"{name}  一次完成 {c['S']}/{c['n']}  可用澄清 {c['C']}  多报或错报 {c['D']}  无效 {c['I']}  未判 {c['U']}")
        if opt.show:
            line = records[keys.index(opt.show)]
            print(line["question"], "预期", line["expected"], "实收", *line["visible"], "依据", line["basis"])
    print("同一批 20 问，六次通路。按首次实际收件计分，不能当作 120 个独立问题。")
    if unknown:
        print(f"有 {unknown} 条收件待判，保留在总分母中。")
    if opt.repeat:
        with redirect_stdout(StringIO()):
            runpy.run_path(str(ROOT/"验安装.py"))["verify_install"]()
        for route in routes:
            replay(ROOT/"framework/desk.py", cases, route, groups["sdk40-local-"+route+"-off"]["records"])
        print("本地两路各复现 20 条实收，模型请求为 0。未调用终端或模型建议。")


if __name__ == "__main__":
    main()
