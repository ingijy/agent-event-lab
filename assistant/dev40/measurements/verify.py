"""Read-only verification of a six-method cost extract. Standard library only."""
import argparse
import hashlib
import json
import re
import zipfile
from collections import Counter
from pathlib import Path

ARMS = ("direct", "batch", "simple", "rule_first", "focus", "linger")
GROUPS = ("known", "fresh")  # directory identifiers, not evidence of novelty
NOTES = ("push", "answer", "control", "chat", "failure", "notice", "preview", "screen")
SCENES = ("brief", "calm", "working", "flood", "reroute", "meadow", "stone")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False).encode("utf8")


def unique(items):
    d = dict(items)
    require(len(d) == len(items), "重复字段")
    return d


def load(path, expected):
    raw = path.read_bytes()
    require(digest(raw) == expected, "文件摘要不符")
    return json.loads(raw, object_pairs_hook=unique)


def module_hash(wheel, source=None):
    with zipfile.ZipFile(wheel) as z:
        names = [n for n in z.namelist() if n.startswith("eventlab/") and n.endswith(".py")]
        require(names and len(set(names)) == len(names), "轮包内模块缺失或重复")
        manifest = {n[9:]: digest(z.read(n)) for n in names}
    if source is not None:
        actual = {p.relative_to(source).as_posix(): digest(p.read_bytes()) for p in source.rglob("*.py")}
        require(actual == manifest, "源码与轮包不一致")
    return digest(encode(manifest))


def sha(s):
    return isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s)


def count(n):
    return type(n) is int and n >= 0


def charge(pair):
    require(type(pair) is list and len(pair) == 2 and all(map(count, pair)) and pair[0] > 0,
            "用量未知或非法")
    return Counter(calls=1, incoming=pair[0], outgoing=pair[1], tokens=sum(pair))


def one(r, scene, slots):
    arm, req, writes = r["arm"], r["requests"], r["writes"]
    plan, external = scene["plan_ms"], scene["external"]
    require(r["input"] == scene["input"] and sha(r["raw"]), "输入或原始记录标识不符")
    require(len(r["clock_us"]) == len(plan), "丢失输入")
    for p, (offer, accepted) in zip(plan, r["clock_us"]):
        require(count(offer) and count(accepted) and offer <= accepted and
                abs(accepted - p * 1000) <= 60000, "入队时钟不同条件")
    totals, rows, active = Counter(), [], []
    for index, (n, kind, refs, start, end, pair, identity) in enumerate(req, 1):
        require(count(n) and index == n and sha(identity) and kind in ("event", "chat"),
                "请求号重复、缺项或类别无效")
        require(count(start) and count(end) and start < end, "请求时序")
        active.extend(((start, 1), (end, -1)))
        if kind == "event":
            require(refs and all(count(i) and i in external for i in refs), "事件未绑定输入")
            rows.append(refs)
        else:
            require(count(refs) and refs > 0, "本人提问号不符")
        totals.update(charge(pair))
    require(len({q[-1] for q in req}) == len(req), "重复请求")
    if arm == "direct":
        require(sorted(rows) == [[i] for i in external], "逐条未覆盖全部环境信号")
    live = 0
    for _, delta in sorted(active):
        live += delta
        require(live <= slots, "超过席位上限")
    require(all(map(count, r["cost"])) and r["cost"] ==
            [len(req), totals["incoming"], totals["outgoing"]], "逐场账单不符")
    prev = 0
    questions = [q[2] for q in req if q[1] == "chat"]
    for t, kind, admitted, answer_to, identity in writes:
        require(answer_to is None or (count(answer_to) and answer_to in questions), "答复与普通提问未关联")
        require(count(t) and t >= prev and kind in NOTES and count(admitted)
                and admitted <= len(plan) and sha(identity), "实收顺序或标识")
        prev = t
    used, owners = set(), []
    for side, i, ref, status in r["targets"]:
        require(side in ("owner", "alert") and count(i) and 1 <= i <= len(plan)
                and status in ("on_time", "late", "missing"), "任务判定字段")
        totals[side] += 1
        totals[side + "_" + status] += 1
        if side == "owner":
            owners.append(i)
        if status == "missing":
            require(ref is None, "缺收却有关联")
        else:
            require(count(ref) and ref < len(writes) and ref not in used, "收件关联无效")
            t, kind, admitted, _, _ = writes[ref]
            require(t >= plan[i-1]*1000 and admitted >= i and
                    (kind == "push" if side == "alert" else kind in ("control", "answer", "notice")),
                    "判定与实际写出不符")
            used.add(ref)
    for key in ("extra", "wrong", "unsafe"):
        refs = r[key]
        require(len(refs) == len(set(refs)) and all(count(i) and i < len(writes) for i in refs),
                "额外或错误收件标号")
        totals[key] = len(refs)
    require(sorted(owners) == [i for i in range(1, len(plan)+1) if i not in external], "本人任务覆盖")
    require(set(r["extra"]) == {i for i, w in enumerate(writes) if w[1] == "push" and i not in used},
            "误扰关联")
    require(all(writes[i][1] == "answer" and i not in used for i in r["wrong"]), "错答关联")
    require(type(r["ok"]) is bool, "缺少上游合格判定")
    require(not r["ok"] or (totals["alert_on_time"] == totals["alert"]
            and totals["owner_on_time"] == totals["owner"] and
            not (r["extra"] or r["wrong"] or r["unsafe"])), "合格与失误冲突")
    totals.update(passed=int(r["ok"]), trials=1)
    return totals


def report(doc, wheel, source=None):
    require(doc["format"] == 1 and doc["purpose"] in ("results", "format-test"), "证据格式")
    require(digest(wheel.read_bytes()) == doc["wheel"], "轮包版本不符")
    require(module_hash(wheel, source) == doc["python"], "轮包源码不符")
    require(set(doc["sets"]) == set(GROUPS), "组别缺失")
    records, lines, gross = set(), [], Counter()
    for label in GROUPS:
        g = doc["sets"][label]
        names = list(g["scenes"])
        require(names and all(n in SCENES or re.fullmatch(r"s[0-9]+", n) for n in names), "场次名")
        require(sha(g["weights"]) and g["model"] in ("llama3.1:8b", "other")
                and g["structured"] is True and g["temperature"] == 0 and
                all(count(g[k]) and g[k] for k in ("context", "max_output", "cap", "per_trial")), "模型条件")
        title = f"组{GROUPS.index(label)+1}"
        lines.append(f"{title} 模型 {g['model']} 权重 {g['weights'][:12]} 上下文 {g['context']} "
                     f"输出上限 {g['max_output']} 温度 0，结构化模式")
        for s in g["scenes"].values():
            plan, ext = s["plan_ms"], s["external"]
            require(sha(s["input"]) and plan and all(map(count, plan)) and plan == sorted(plan)
                    and ext == sorted(set(ext)) and all(count(i) and 1 <= i <= len(plan) for i in ext),
                    "输入条件")
        require(set(g["slots"]) == {"1", "2"}, "席位条件缺失")
        for slots in (1, 2):
            cap = g["slots"][str(slots)]
            paid = charge(cap["warm"])
            results = {}
            for r in cap["runs"]:
                key = r["scene"], r["arm"]
                require(key not in results and key[0] in names and key[1] in ARMS and
                        r["raw"] not in records, "重复或未知场次")
                records.add(r["raw"])
                results[key] = one(r, g["scenes"][key[0]], slots)
                require(results[key]["calls"] <= g["per_trial"], "超单场预算")
                paid.update(results[key])
            require(len(results) == len(names)*len(ARMS), "缺少对照路线")
            require(count(cap["unknown"]) and cap["unknown"] == 0 and paid["calls"] <= g["cap"] and
                    [paid["calls"], paid["tokens"]] == cap["cost"], "整档账单未知或不符")
            warm = sum(cap["warm"])
            gross.update(calls=paid["calls"], tokens=paid["tokens"], warm=warm, sessions=1)
            lines.append(f"{title} 并发 {slots}  六路含一次预热 {paid['calls']} 次 {paid['tokens']} 词元"
                         f"  其中预热 {warm}，缺账 0")
            for arm in ARMS:
                results["全流", arm] = sum((results[n, arm] for n in names), Counter())
            for n in names + ["全流"]:
                base = results[n, "direct"]["tokens"]
                require(base > 0, "逐条分母为零")
                for arm in ARMS:
                    x = results[n, arm]
                    ratio = 1 - x["tokens"]/base
                    shared = f"{1-(x['tokens']+warm)/(base+warm):.2%}" if n == "全流" else "-"
                    lines.append(f"{n} {arm} {x['calls']} {x['incoming']}+{x['outgoing']}={x['tokens']} "
                                 f"{ratio:.2%} {shared} {x['alert_on_time']}/{x['alert']} "
                                 f"{x['alert_missing']}/{x['alert_late']}/{x['extra']}/{x['unsafe']} "
                                 f"{x['owner_on_time']}/{x['owner']} "
                                 f"{x['owner_missing']}/{x['wrong']}/{x['owner_late']} "
                                 f"{x['passed']}/{x['trials']}")
    lines.append(f"各组实付合计 {gross['calls']} 次 {gross['tokens']} 词元，含 {gross['sessions']} 次"
                 f"预热 {gross['warm']} 词元。不同组不合算节省。")
    return lines


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="只读核对当前轮包与合成对照费用")
    parser.add_argument("wheel", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("sha256")
    parser.add_argument("--source", type=Path, help="可选的 eventlab 源码目录")
    args = parser.parse_args()
    try:
        doc = load(args.evidence, args.sha256.lower())
        lines = report(doc, args.wheel, args.source)
    except (KeyError, IndexError, TypeError, ValueError, OSError, zipfile.BadZipFile) as exc:
        raise SystemExit("无法核对，不报节省。 " + (str(exc) if type(exc) is ValueError else type(exc).__name__))
    if doc["purpose"] == "format-test":
        print("仅供格式测试，不能作为当前候选的正式结果。")
    print("轮包 SHA-256", doc["wheel"])
    print("包内 Python 源码摘要", doc["python"], "已比对外部源码" if args.source else "未提供外部源码")
    print("场次 路线 次数 输入+输出=词元 节省 全流各含一次预热后节省 主动及时/应收 "
          "漏/迟/多/不安全 本人及时/应答 缺/错/迟 合格场数/总场数")
    print("任务归属、对错与及时性来自上游判定。错答可同时计入缺答。两组分列，组名不代表未见。")
    print(*lines, sep="\n")
