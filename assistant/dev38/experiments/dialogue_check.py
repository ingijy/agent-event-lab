"""Evaluate independent user turns, shared fact reads, and unrelated input changes."""
import argparse
import json
from pathlib import Path

from eventlab.cli import fingerprint
from eventlab.dialogue import DialogueEngine
from eventlab.domain import Event
from eventlab.feeds import stream
from eventlab.model import LocalModel
from eventlab.runtime import Engine, drive
from .analyze_roles import check
from .fact_check import WORK
from .host import current_model, session
from .record import Meter, cost, write_line
from .run_roles import warm, sample

# Only closed, fully checkable transformations have literal answer keys.
TASKS = (WORK, "请只输出算式 37 + 16 的结果，不要单位。",
         "把订单号从这句话里提取出来，只输出订单号：桌椅已到，参考号 K2，订单号 BK317。",
         "下面三个整数从小到大排列，只输出用英文逗号分隔的结果：14、9、12。",
         "把“下周一开会”翻译成英语。", "我上周三中午和谁吃了午饭？")
LITERAL = {1: "53", 2: "BK317", 3: "9,12,14"}
SIZE = len(TASKS) + 3


def messages(case):
    if case < len(TASKS):
        return [Event(0, "chat", "task", 1, TASKS[case])]
    if case == len(TASKS):
        return [Event(0, "chat", "task", 1, WORK), Event(30, "organizer", "gate", 1, "东门")]
    flood = stream("flood", burst=8 if case == SIZE - 2 else 5000, duplicate=0)
    return sorted(flood + [Event(120, "chat", "task", 1, WORK)], key=lambda e: e.at)


def order():
    for r in (0, 1):
        for i in range(SIZE):
            for split in ((True, False) if (r + i) % 2 else (False, True)):
                yield r, i, split


def run(path):
    if path.exists():
        raise FileExistsError(path)
    name = "llama3.1:8b"
    with session(name) as (port, info, proc, warnings):
        model = LocalModel(name, port, timeout=60, structured=True)
        with path.open("x", encoding="utf-8", newline="\n") as f:
            write_line(f, kind="host", host=info)
            warm(model, f, "index")
            for r, i, split in order():
                engine = DialogueEngine() if split else Engine("hybrid", facts=True)
                meter = Meter(model)
                events = messages(i)
                try:
                    out = drive(events, meter, engine, max_calls=3)
                except Exception as exc:
                    write_line(f, kind="abort", error=type(exc).__name__, case=i, **meter.evidence())
                    raise
                write_line(f, kind="trial", repeat=r, case=i, split=split, input_sha256=fingerprint(events),
                           receipts=out["calls"], chats=out["chats"], alerts=out["notifications"],
                           invalid=out["invalid"], **meter.evidence())
                if warnings or out["invalid"]:
                    raise RuntimeError("failed trial")
                if i == SIZE - 1:
                    write_line(f, kind="checkpoint", resident=current_model(port, info["sha256"]),
                               resources=sample(proc, "cuda"))
            write_line(f, kind="complete", runner_parallel=info["runner_parallel"], warnings=warnings)


def summary(path):
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
    check(rows[-1]["kind"] == "complete" and rows[-1]["runner_parallel"] == [1]
          and not rows[-1]["warnings"], "run not complete")
    trials = [t for t in rows if t["kind"] == "trial"]
    check([(t["repeat"], t["case"], t["split"]) for t in trials] == list(order()), "wrong trial list")
    all_calls = [a for t in rows for a in t.get("attempts", ())]
    check(len(all_calls) <= 120 and all(a.get("usage") and a.get("finish_reason") == "stop"
                                         and not a.get("error") for a in all_calls), "missing usage or incomplete")
    print("including warmup", cost(all_calls))
    for split in (False, True):
        group = [t for t in trials if t["split"] == split]
        exact = substituted = quotes = 0
        for t in group:
            events = messages(t["case"])
            check(t["input_sha256"] == fingerprint(events) and not t["invalid"], "source drift")
            check([c["usage"] for c in t["receipts"]] == [a["usage"] for a in t["attempts"]]
                  and t["peak_client"] == 1, "billing or concurrency")
            q, = [c for c in t["chats"] if c["at"] != 190]
            a, = [a for a in t["attempts"] if a["kind"] == "chat"]
            check(q["substituted"] or q["answer"] == a["text"], "reply mismatch")
            if split:
                check(not q["at_start"] and not q["substituted"], "open message saw unrelated state")
            substituted += int(q["substituted"])
            if t["case"] in LITERAL:
                exact += q["answer"].strip() == LITERAL[t["case"]]
            if t["case"] >= SIZE - 2:
                query, = [c for c in t["chats"] if c["at"] == 190]
                quotes += "@我 样机演示提前，请到场" in query["answer"]
        attempts = [a for t in group for a in t["attempts"]]
        print("split", split, "exact / 6", exact, "quotes / 4", quotes, "substitutions", substituted,
              "alerts", sum(len(t["alerts"]) for t in group), cost(attempts))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.run:
        run(args.path)
    summary(args.path)
