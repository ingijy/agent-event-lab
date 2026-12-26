"""Recount the published 5b2d390 receipts and bills without importing the experiment."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
from typing import NamedTuple


# Pin the public evidence, not the other checkout's code or a moving branch.
DIGESTS = {
    "runs.jsonl": "51a717457c544c8241b875201ac921ae9acbb779b1ea4e2e8a72cdbf86dc18f5",
    "expected.json": "6a344ccf389cb8b1a8e8e9eccb4333af7ebc4cccb659a2c2bd976d06a27e87cb",
    "second-review.json": "036184cbb89a5008bc3406b22cbb8927df90c989daa57003ac329f21566397ac",
}


def evidence(root, name):
    data = (root / "evidence" / "orders" / name).read_bytes()
    if sha256(data).hexdigest() != DIGESTS[name]:
        raise ValueError(f"证据版本不符，请检查 5b2d390 的 {name}")
    return data


def budget(baseline, candidate):
    """Integer slack under 5 * candidate <= baseline, including equal added costs."""
    slack = baseline - 5 * candidate
    return slack // 5, max(0, slack // 4 + 1)


class Counts(NamedTuple):
    costs: dict
    scenes: dict
    writes: Counter
    incorrect: dict
    wrong_orders: int
    required: int
    on_time: int
    passed_streams: int

    def paired(self, channel):
        baseline = self.incorrect.get(("B0", channel), set())
        candidate = self.incorrect.get(("R", channel), set())
        return baseline & candidate, baseline - candidate, candidate - baseline


def recount(trials, targets):
    costs = defaultdict(Counter)
    scenes = defaultdict(Counter)
    writes = Counter()
    incorrect = defaultdict(set)
    wrong = set()
    required = on_time = passed = 0
    per_run = {}
    for run in trials:
        arm, scene, role = run["arm"], run["scene"], run["role"]
        orders = {order["event"]: order for order in run["orders"]}
        per_run[arm, scene, role] = 0
        for call in run["calls"]:
            kind = "group" if orders.keys() & set(call["events"]) else call["kind"]
            tokens = sum(call["usage"])
            costs[arm][kind] += tokens
            scenes[arm][scene] += tokens
            per_run[arm, scene, role] += tokens
        if arm not in ("B0", "R"):
            continue
        received = {row["event"]: row for row in run["receipts"]}
        for index, (event, order) in enumerate(orders.items()):
            wanted = role in targets[scene][index]
            if not wanted and event in received:
                channel = received[event]["channel"]
                incorrect[arm, channel].add((scene, role, event))
            if arm != "R":
                continue
            required += wanted
            if wanted != (event in received):
                wrong.add((scene, index))
            if event in received:
                row = received[event]
                writes[row["channel"]] += 1
                on_time += wanted and row["end"] - order["sent"] <= 3000

    for (arm, scene, role), cost in per_run.items():
        if arm == "R":
            passed += 5 * cost <= per_run["B0", scene, role]
    return Counts(costs, scenes, writes, dict(incorrect), len(wrong), required, on_time, passed)


def savings_without(scenes, count):
    """Remove whole activities, keeping both roles and both methods paired."""
    for omitted in combinations(sorted(scenes["B0"]), count):
        keep = scenes["B0"].keys() - set(omitted)
        base, candidate = (sum(scenes[a][s] for s in keep) for a in ("B0", "R"))
        yield base, candidate


def report(root):
    def labels(name):
        return [s["targets"] for s in json.loads(evidence(root, name))["streams"]]

    targets = labels("expected.json")
    if targets != labels("second-review.json"):
        raise ValueError("两套参考收件名单不一致")
    trials = [json.loads(line, parse_float=Decimal)
              for line in evidence(root, "runs.jsonl").splitlines()]
    result = recount(trials, targets)
    costs = result.costs
    for arm in ("B0", "B1", "R"):
        bill = costs[arm]
        print(f"{arm}  群工单 {bill['group']:,}  其他事件 {bill['event']:,}  "
              f"前台问答 {bill['chat']:,}  合计 {bill.total():,} Token")
    b, r = costs["B0"].total(), costs["R"].total()
    print(f"R 对 B0 整场节省 {1-r/b:.2%}，仅群工单节省 "
          f"{1-costs['R']['group']/costs['B0']['group']:.2%}，"
          f"整场对 B1 节省 {1-r/costs['B1'].total():.2%}")
    print(f"其他事件占总节省的 {(costs['B0']['event']-costs['R']['event'])/(b-r):.2%}")
    total = sum(map(len, targets))
    print(f"R 按时应收 {result.on_time}/{result.required}，整单全对 {total-result.wrong_orders}/{total}")
    for channel, name in (("push", "弹窗"), ("digest", "清单")):
        both, removed, added = result.paired(channel)
        print(f"R {name}错收 {len(both)+len(added)}/{result.writes[channel]}，"
              f"共同 {len(both)}，仅 B0 {len(removed)}，仅 R {len(added)}")
        print("  仅 R 错收 (scene, role, event)", sorted(added))
    streams = sum(t["arm"] == "R" for t in trials)
    print(f"逐流节省至少八成 {result.passed_streams}/{streams}")
    for k in (1, 2):
        pairs = list(savings_without(result.scenes, k))
        print(f"去掉 {k} 场活动后低于八成的组合 {sum(5*y>x for x, y in pairs)}/{len(pairs)}")
    spare, first = budget(b, r)
    print(f"只给 R 增加用量，余量 {spare} Token。两组各增加 {first} Token 时首次低于八成。")
    queries = sum(c["kind"] == "chat" for t in trials if t["arm"] == "R" for c in t["calls"])
    shared, remainder = divmod(costs["R"]["chat"] * streams, queries)
    if remainder:
        raise ValueError("新增问答预算不是整数")
    print(f"算术情景，按历史均值每条流各加一问。每组多 {shared} Token，节省 {(b-r)/(b+shared):.2%}。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="解压后的 5b2d390 目录，内含 evidence/orders")
    try:
        report(parser.parse_args().root)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
