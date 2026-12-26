"""Compare recorded recipients and token bills without changing replay.py."""
from collections import Counter
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from lab import orders
from replay import verify


def breakdown(streams, labels, trials):
    """Use the existing checks before pairing independent replays by recipient."""
    metrics, _ = orders.tally(streams, labels, trials)
    costs = {arm: Counter() for arm in metrics}
    extras = {arm: {"push": set(), "digest": set()} for arm in metrics}
    for trial in trials:
        arm, scene, role = trial["arm"], trial["scene"], trial["role"]
        targets = dict(zip(orders.EVENTS, labels[scene]["targets"], strict=True))
        for row in trial["receipts"]:
            event = row["event"]
            if role not in targets[event]:
                extras[arm][row["channel"]].add((scene, role, event))
        for call in trial["calls"]:
            if call["kind"] == "chat":
                group = "chat"
            elif targets.keys() & set(call["events"]):
                group = "orders"
            else:
                group = "other"
            # A multi-order request has a single bill.
            costs[arm][group] += sum(call["usage"])
    for arm, row in metrics.items():
        orders.require(sum(costs[arm].values()) == row["tokens"], "token total")
        orders.require(sum(map(len, extras[arm].values())) == row["extra"], "extra total")
    return costs, extras


def main():
    verify(ROOT)
    streams, labels, trials = orders.load()
    costs, extras = breakdown(streams, labels, trials)
    print("方法  群工单  其他后台  前台问答  总 Token  多发弹窗  多发清单")
    for arm, bill in costs.items():
        print(f"{arm:4} {bill['orders']:6} {bill['other']:8} {bill['chat']:8} "
              f"{sum(bill.values()):9} {len(extras[arm]['push']):8} {len(extras[arm]['digest']):8}")
    before, after = extras["B0"]["push"], extras["R"]["push"]
    for title, keys in [("共同多发", before & after), ("仅 B0 多发", before - after),
                        ("仅 R 多发", after - before)]:
        print(f"\n{title} {len(keys)} 份弹窗")
        for scene, role, event in sorted(keys):
            name = streams[scene]["profiles"][role]
            print(f"  scene={scene} role={role} event={event}  {name}")


if __name__ == "__main__":
    main()
