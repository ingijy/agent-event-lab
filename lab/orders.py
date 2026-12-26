"""Score both the expected people and the entire recipient set, using completed writes."""
from collections import Counter, defaultdict
import json
import math
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / "evidence" / "orders"
EVENTS = (3, 4, 5, 6, 8, 9, 11, 12, 30, 31, 32, 33)
ARMS = {"B0": "逐条问模型", "B1": "整批问模型", "V": "按原文投票", "L": "提到就发",
        "H": "保留整批上下文", "R": "仅未决项问模型"}
LIMIT_MS = 3000


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def load():
    def read(name):
        return json.loads((PATH / name).read_bytes())["streams"]
    streams = read("messages.json")
    primary, secondary = read("expected.json"), read("second-review.json")
    require(len(streams) == len(primary) == len(secondary) == 6, "expected six activities")
    for a, b in zip(primary, secondary):
        require(a["targets"] == b["targets"] and not b["uncertain"], "reference mismatch")
    trials = [json.loads(line) for line in (PATH / "runs.jsonl").read_bytes().splitlines()]
    return streams, primary, trials


def tally(streams, labels, trials):
    require(len(streams) == len(labels) == 6, "activity count")
    expected = {}
    for group, (stream, label) in enumerate(zip(streams, labels, strict=True)):
        require(len(stream["profiles"]) == 2 and len(stream["texts"]) == len(label["targets"]) == 12,
                "activity shape")
        for number, owners in enumerate(label["targets"], 1):
            require(owners in ([], [0], [1], [0, 1]), "unknown role")
            expected[group, number] = set(owners)
    wanted = {(arm, group, role) for arm in ARMS for group in range(6) for role in (0, 1)}
    observed = [(r["arm"], r["scene"], r["role"]) for r in trials]
    require(Counter(observed) == Counter(wanted), "missing or duplicate trial")
    require(len(set(t["trial"] for t in trials)) == len(trials), "duplicate trial identifier")
    fingerprints = {}
    receipts = defaultdict(dict)
    costs, calls = {}, Counter()
    for t in trials:
        arm, g, r = t["arm"], t["scene"], t["role"]
        uri = arm, g, r
        require(t["role_name"] == streams[g]["profiles"][r], "recipient changed")
        require(fingerprints.setdefault(g, t["input_sha256"]) == t["input_sha256"], "inputs differ")
        require(tuple(o["event"] for o in t["orders"]) == EVENTS, "order sequence")
        orders = {o["event"]: o for o in t["orders"]}
        sent = arrived = 0
        for order in orders.values():
            require(sent <= order["sent"] <= order["arrived"] and arrived <= order["arrived"]
                    and math.isfinite(order["arrived"]), "order clock")
            sent, arrived = order["sent"], order["arrived"]
        require([c["events"] for c in t["calls"] if c["kind"] == "chat"] == [[1], [13], [34]],
                "missing or out-of-order foreground questions")
        costs[uri] = 0
        billed = set()
        for c in t["calls"]:
            require(c["kind"] in {"chat", "event"}, "unknown call type")
            ids = c["events"]
            if orders.keys() & set(ids):
                require(c["kind"] == "event" and set(ids) <= orders.keys()
                        and not billed.intersection(ids) and len(set(ids)) == len(ids), "order mapping")
                billed.update(ids)
                messages = [[j, streams[g]["texts"][EVENTS.index(ev)]] for j, ev in enumerate(ids, 1)]
                require(json.loads(c["input"]) == {"岗位": t["role_name"], "消息": messages},
                        "model received other text")
                reply = json.loads(c["reply"])
                require(set(reply) == {str(j) for j, _ in messages}
                        and set(reply.values()) <= {"是", "否"}, "unexpected reply format")
            usage = c.get("usage")
            require(isinstance(usage, list) and len(usage) == 2
                    and all(type(n) is int and n >= 0 for n in usage), "invalid usage")
            costs[uri] += sum(usage)
            calls[arm] += 1
        for row in t["receipts"]:
            event = row["event"]
            require(event in orders and row["trial"] == t["trial"], "invalid receipt link")
            number = EVENTS.index(event) + 1
            source = orders[event]
            require(row["body"] == f"工单 c{number:02} · {streams[g]['texts'][number - 1]}", "wrong text")
            require(row["channel"] == ("digest" if event < 29 else "push"), "wrong channel")
            times = [source["sent"], source["arrived"], row["start"], row["end"]]
            require(all(math.isfinite(tick) for tick in times) and times == sorted(times), "time order")
            box = receipts[arm, g, number]
            require(r not in box, "duplicate receipt")
            box[r] = round(row["end"] - source["sent"], 4)
    metrics = {}
    for arm in ARMS:
        m = Counter(calls=calls[arm], tokens=sum(n for (a, _, _), n in costs.items() if a == arm))
        for (g, number), owners in expected.items():
            box = receipts[arm, g, number]
            actual = set(box)
            m["orders"] += 1
            m["required"] += len(owners)
            m["missing"] += len(owners - actual)
            m["extra"] += len(actual - owners)
            m["exact"] += owners == actual
            m["on_time"] += sum(box[r] <= LIMIT_MS for r in actual & owners)
            m["late"] += sum(box[r] > LIMIT_MS for r in actual & owners)
        m["streams_at_80"] = sum(
            5 * costs[arm, g, r] <= costs["B0", g, r] for g in range(6) for r in (0, 1)
        )
        metrics[arm] = m
    return metrics, receipts


def report():
    streams, labels, trials = load()
    metrics, actual = tally(streams, labels, trials)
    for arm, title in ARMS.items():
        row = metrics[arm]
        print(f"  {title}   {row['tokens']:,} Token   "
              f"按时 {row['on_time']}/{row['required']}   多发 {row['extra']} 份   "
              f"整单发对 {row['exact']}/{row['orders']}")
    result = metrics["R"]
    for arm in ["B0", "B1"]:
        baseline = metrics[arm]["tokens"]
        print(f"  仅未决项问模型，较{ARMS[arm]}节省 {1-result['tokens']/baseline:.2%}")
    print(f"  单独节省至少八成的回放有 {result['streams_at_80']}/12。整场用量含前台问答。")
    print("  园艺组第 10 张", streams[5]["texts"][9])
    print("  应提醒", "、".join(streams[5]["profiles"][r] for r in labels[5]["targets"][9]))
    print("  实际记录", "、".join(streams[5]["profiles"][r] for r in sorted(actual["R", 5, 10])))
    return metrics
