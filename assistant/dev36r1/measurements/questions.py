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
PIN = "3da879fcb37960effd2bdd8b1afb2701407e34a7d661322a2237e00e4d7dd99f"
WHEEL = "47a77ed6b924f3f6680f71f147917fea4e0ff9bfb4e04ace39a2e948215d162a"
ADAPTER = "9f9dd31c6de7acec141377bc336be38432246a8addaea3789a9e60e7dbc58dda"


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
    hub, rows = desk["connect"](source)
    queue = Queue()

    def receive(note):
        if note.kind != "chat":
            queue.put(note)
        return True

    app = FocusSession(hub, receiver=receive, work="local", window=65, status_sources=tuple(hub.feeds),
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
                check(getattr(note, "input_seq", None) == i, f"{route} 回送题号变化 {i}")
                check([note.label + "  " + note.text] == expected[i-1]["visible"],
                      f"{route} 实收有变 {item['id']}，请保留并重新判定")
        finally:
            hub.close()
        summary = task.result(timeout=8)
        check(not summary["calls"] and queue.empty(), "未预期的调用或写出")


def main():
    arg = argparse.ArgumentParser(description="核对同一批问法的工程标注。保留首次错误和回答不全。")
    arg.add_argument("--repeat", action="store_true", help="使用已安装环境真实复查两种本地入口")
    arg.add_argument("--show", help="按题号显示原问题、预期与收件")
    opt = arg.parse_args()
    check(sys.flags.isolated and sys.dont_write_bytecode and __debug__, "请用 -I -B 运行")
    doc = read(HERE/"language.json", PIN)
    check(doc["wheel"] == WHEEL, "测量包身份不符")
    check(sha256((ROOT/"agent_event_lab-0.4.0.dev36-py3-none-any.whl").read_bytes()).hexdigest() == WHEEL, "安装件不同")
    read(HERE/"signals.json", doc["inputs"]["data.json"])
    cases, groups = doc["cases"], doc["results"]
    keys = [x["id"] for x in cases]
    check(len(cases) == len(set(keys)) == 20 and len(groups) == 6, "不完整")
    if opt.show and opt.show not in keys:
        arg.error("请选择 " + ", ".join(keys))
    local = None
    for name, group in groups.items():
        records = group["records"]
        check([x["id"] for x in records] == keys and
              [x["question"] for x in records] == [x["text"] for x in cases], "顺序或提问变化")
        for part, counts in group["totals"].items():
            result = Counter(x["result"] for x in records if part == "all" or x["request"] == part)
            check(counts["n"] == sum(result.values()) and all(result[k] == counts[k] for k in "SCDI"), "分项计数有误")
        if group["mode"] == "local":
            actual = [r["visible"] for r in records]
            if local is None:
                local = actual
            check(actual == local, "本地入口间收件不一致")
        c = group["totals"]["all"]
        print(f"{name}  一次完成 {c['S']}/{c['n']}  可用澄清 {c['C']}  多报或错报 {c['D']}  无效 {c['I']}")
        if opt.show:
            line = records[keys.index(opt.show)]
            print(line["question"], "预期", line["expected"], "实收", *line["visible"], "依据", line["basis"])
    print("同一批 20 问，六次通路。按原工程标注复算，不能当作 120 个独立问题。")
    if opt.repeat:
        check(sha256((ROOT/"framework/desk.py").read_bytes()).hexdigest() == ADAPTER, "来源工具不同")
        with redirect_stdout(StringIO()):
            runpy.run_path(str(ROOT/"验安装.py"))["verify_install"]()
        for route in ("notify", "refresh"):
            replay(ROOT/"framework/desk.py", cases, route, groups["sdk36-local-"+route+"-off"]["records"])
        print("本地两路各复现 20 条实收，模型请求为 0。复现包含原来的答错。")


if __name__ == "__main__":
    main()
