"""Counterfactual recipient check. Keep every original request, reply, bill and retained timestamp."""
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import replay
from lab import orders
from lab.order_guard import exclusion_reason


def deliveries(trials, arm):
    """The group, role and event identify a write, even if the same text recurs."""
    return {(t["scene"], t["role"], row["event"]): row["channel"]
            for t in trials if t["arm"] == arm for row in t["receipts"]}


def exclusions(streams, proposed):
    removed = {}
    for key in proposed:
        group, role, event = key
        stream = streams[group]
        reason = exclusion_reason(stream["profiles"][role], stream["texts"][orders.EVENTS.index(event)])
        if reason:
            removed[key] = reason
    return removed


def project(trials, removed):
    """Make a separate R receipt list. No changes to the other arms or to any calls."""
    projected = []
    for t in trials:
        if t["arm"] == "R":
            keep = [r for r in t["receipts"] if (t["scene"], t["role"], r["event"]) not in removed]
            t = dict(t, receipts=keep)
        projected.append(t)
    return projected


def first_in_pairs(trials):
    """Deliberately bad control. Drop the first slot of every two-order R request."""
    return {(t["scene"], t["role"], c["events"][0])
            for t in trials if t["arm"] == "R" for c in t["calls"]
            if c["kind"] == "event" and len(c["events"]) == 2
            and all(e in orders.EVENTS for e in c["events"])}


def wrong_orders(writes, wanted):
    """Count a mismatched list only once, even if two jobs got it by mistake."""
    return {(group, event) for group, _, event in wanted ^ writes.keys()}


def model_reply(trial, event):
    for call in trial["calls"]:
        if event in call["events"]:
            pos = call["events"].index(event) + 1
            answer = json.loads(call["reply"])[str(pos)]
            return answer, pos, len(call["events"])
    return None


def trace(trial, event):
    reply = model_reply(trial, event)
    if reply is None:
        return f"{trial['trial']} 未交模型"
    answer, pos, size = reply
    return f"{trial['trial']} {answer} {pos}/{size}"


def summarize(title, metrics, writes, wanted):
    counts = Counter(writes.values())
    extra = Counter(channel for key, channel in writes.items() if key not in wanted)
    print(f"{title}  按时 {metrics['on_time']}/{metrics['required']}  漏 {metrics['missing']}  "
          f"迟 {metrics['late']}  多发 {metrics['extra']}  "
          f"整单全对 {metrics['exact']}/{metrics['orders']}  "
          f"错弹窗 {extra['push']}/{counts['push']}  错清单 {extra['digest']}/{counts['digest']}  "
          f"调用 {metrics['calls']} 次  {metrics['tokens']:,} Token")


def main():
    replay.verify(ROOT)
    streams, labels, trials = orders.load()
    baseline, _ = orders.tally(streams, labels, trials)
    replay.validate_orders(baseline)
    h, r = (deliveries(trials, arm) for arm in ("H", "R"))
    removed = exclusions(streams, r)
    candidate = project(trials, removed)
    position = project(trials, first_in_pairs(trials))

    # All arms, including the failing control, use the same original scorer.
    wanted = {(g, role, event) for g, row in enumerate(labels)
              for event, roles in zip(orders.EVENTS, row["targets"], strict=True) for role in roles}
    # Count new extra recipients separately from previously correct whole orders.
    added = r.keys() - wanted - h.keys()
    wrong_r = wrong_orders(r, wanted)
    new = wrong_r - wrong_orders(h, wanted)
    print("历史记录与两种离线推演。沿用原写完时刻，未测新延迟。")
    summarize("整批 H", baseline["H"], h, wanted)
    summarize("存疑 R", baseline["R"], r, wanted)
    print(f"从 H 到 R，新增错收 {len(added)} 份，新增错单 {len(new)} 张。")
    for name, edited in [("R 按位置删除（反例）", position), ("R 按原文复查", candidate)]:
        metrics, _ = orders.tally(streams, labels, edited)
        after = deliveries(edited, "R")
        wrong = wrong_orders(after, wanted)
        summarize(name, metrics["R"], after, wanted)
        print(f"  新增错单中改对 {len(new - wrong)}/{len(new)}，"
              f"原本 R 正确而改错 {len(wrong - wrong_r)} 张。")

    calls = [c for t in candidate if t["arm"] == "R" for c in t["calls"]]
    inputs, outputs = (sum(c["usage"][i] for c in calls) for i in range(2))
    print(f"R 复查仍计整场输入 {inputs:,}、输出 {outputs:,}，含前台问答。")
    print("组/单（从 1 起） · 岗位 · 渠道 · 事件号 · H 与 R 的回放号、原答、批内位置 · 复查结果")
    by_run = {(t["arm"], t["scene"], t["role"]): t for t in trials}
    for key in sorted(added | removed.keys()):
        g, role, event = key
        who = streams[g]["profiles"][role]
        channel = {"push": "弹窗", "digest": "清单"}[r[key]]
        h_call, r_call = (trace(by_run[a, g, role], event) for a in ("H", "R"))
        kind = "新增错收" if key in added else "共同错收"
        if key in wanted:
            kind = "应收误拦"
        print(f"{kind}  {g+1}/{orders.EVENTS.index(event)+1}  {who}  {channel}  {event}  "
              f"H {h_call}  R {r_call}  {removed.get(key, '保留')}")

    if inputs + outputs != baseline["R"]["tokens"] or len(calls) != baseline["R"]["calls"]:
        raise ValueError("R 复查改变了原账单")
    if removed.keys() & wanted or new <= wrong_orders(deliveries(candidate, "R"), wanted):
        raise ValueError("复查误拦应收或没有修正新增错单")


if __name__ == "__main__":
    main()
