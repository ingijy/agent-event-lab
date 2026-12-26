"""Read-only assignment check. No requests, notifications or new timestamps."""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import guard_orders as guard
import replay
from lab import orders
from lab.assignment import DONE, HANDOFF, scope_reason
from lab.order_guard import exclusion_reason
from lab.orders import require

MASKS = (frozenset(), frozenset({0}), frozenset({1}), frozenset({0, 1}))


def mentions(profiles, text):
    return frozenset(i for i, role in enumerate(profiles) if role in text)


def review(profiles, text, proposed):
    """Each check sees just one text and names. Neither check sees other decisions."""
    before = frozenset(i for i in proposed if not exclusion_reason(profiles[i], text))
    if len(profiles) != 2:
        return before, before, {}
    removed = {}
    for i in before:
        reason = scope_reason(profiles[i], text, profiles[1 - i])
        if reason:
            removed[i] = reason
    return before, before - removed.keys(), removed


def history():
    replay.verify(ROOT)
    streams, labels, trials = orders.load()
    scores, _ = orders.tally(streams, labels, trials)
    replay.validate_orders(scores)
    h, r = (guard.deliveries(trials, arm) for arm in ("H", "R"))
    literal, old, delta = set(), set(), {}
    for g, stream in enumerate(streams):
        roles = stream["profiles"]
        for event, text in zip(orders.EVENTS, stream["texts"], strict=True):
            literal.update((g, i, event) for i in mentions(roles, text))
            proposed = {i for i in (0, 1) if (g, i, event) in r}
            before, _, removed = review(roles, text, proposed)
            old.update((g, i, event) for i in proposed - before)
            delta.update({(g, i, event): why for i, why in removed.items()})
    require(literal == guard.deliveries(trials, "L").keys(), "mention baseline differs from L")
    require(old == guard.exclusions(streams, r).keys(), "previous guard changed")

    wanted = {(g, i, event) for g, row in enumerate(labels)
              for event, owners in zip(orders.EVENTS, row["targets"], strict=True) for i in owners}
    new = guard.wrong_orders(r, wanted) - guard.wrong_orders(h, wanted)
    print(f"历史 72 单，沿用写入时刻。提及即发逐项匹配 L 的 {len(literal)} 份收件。")
    guard.summarize("R 原记录", scores["R"], r, wanted)
    failures = []
    original = deepcopy(trials)
    for title, omitted in [("R 上轮", old), ("R 本轮", old | delta.keys())]:
        edited = guard.project(trials, omitted)
        totals, _ = orders.tally(streams, labels, edited)
        actual = guard.deliveries(edited, "R")
        guard.summarize(title, totals["R"], actual, wanted)
        failures.append(guard.wrong_orders(actual, wanted))
        for a, b in zip(original, edited, strict=True):
            kept = [row for row in a["receipts"] if a["arm"] != "R"
                    or (a["scene"], a["role"], row["event"]) not in omitted]
            require(b == dict(a, receipts=kept), "call, cost or retained write changed")
    for (g, i, event), why in sorted(delta.items()):
        print(f"  {g+1}/{orders.EVENTS.index(event)+1} {streams[g]['profiles'][i]}  {why}")
    calls = [c for t in original if t["arm"] == "R" for c in t["calls"]]
    inputs, outputs = (sum(c["usage"][i] for c in calls) for i in (0, 1))
    print(f"R 逐次核对输入 {inputs:,}、输出 {outputs:,}，含前台问答。")
    print(f"新增错单仍错 {len(new & failures[0])} → {len(new & failures[1])}，共 {len(new)} 单")
    require(len(new & failures[0]) == 2 and new.isdisjoint(failures[1]), "unresolved new orders")
    require(failures[1] <= failures[0] and not wanted & (old | delta.keys()), "historical loss")
    return streams


def read_locked(name):
    folder = ROOT / "scope"
    data = (folder / name).read_bytes()
    entry = f"{sha256(data).hexdigest()}  {name}"
    require(entry in (folder / "SHA256SUMS").read_text("utf8").splitlines(), "changed " + name)
    return json.loads(data)


def predict(streams, historical):
    """Commit to decisions for every possible upstream roster before opening references."""
    require(len(streams) == len({s["name"] for s in streams}) == 12, "activity count")
    roles = {p for s in historical for p in s["profiles"]}
    texts = {t for s in historical for t in s["texts"]}
    decisions = {}
    for s in streams:
        profiles = s["profiles"]
        require(len(profiles) == len(set(profiles)) == 2 and roles.isdisjoint(profiles), "roles")
        roles.update(profiles)
        require(len(s["texts"]) == 12, "order count")
        for number, text in enumerate(s["texts"], 1):
            require(text.strip() and text not in texts, "duplicate or empty order")
            texts.add(text)
            masks = {p: review(profiles, text, p) for p in MASKS}
            decisions[s["name"], number] = mentions(profiles, text), masks
    return decisions


def references(rows):
    targets = {}
    for row in rows:
        require(len(row["targets"]) == 12, "reference count")
        for n, owners in enumerate(row["targets"], 1):
            key = row["name"], n
            require(key not in targets and owners in ([], [0], [1], [0, 1])
                    and all(type(i) is int for i in owners), "invalid reference")
            targets[key] = frozenset(owners)
    return targets


def totals(results, targets):
    require(results.keys() == targets.keys(), "missing or extra order")
    counts = Counter()
    for k, wanted in targets.items():
        actual = results[k]
        counts.update(required=len(wanted), missing=len(wanted - actual),
                      extra=len(actual - wanted), exact=int(wanted == actual), sent=len(actual))
    return counts


def compare(decisions, targets):
    require(decisions.keys() == targets.keys(), "reference mismatch")
    literal, previous, final, reasons = {}, {}, {}, {}
    losses = []
    for k, (mentioned, masks) in decisions.items():
        literal[k] = mentioned
        previous[k], final[k], reasons[k] = masks[mentioned]
        for p in MASKS:
            old, kept, _ = masks[p]
            require(kept <= old <= p, "added a recipient")
            if (p - kept) & targets[k]:
                losses.append((k, sorted(p), sorted((p - kept) & targets[k])))

    silent = dict.fromkeys(targets, frozenset())
    print(f"\n新活动共 {len(targets)} 单，只比较候选名单。没有新模型调用或计时。")
    for title, row in [("提及即发", literal), ("加上轮复查", previous), ("再加本轮复查", final),
                       ("全部静默（反例）", silent)]:
        m = totals(row, targets)
        print(f"{title}  保留应收 {m['required'] - m['missing']}/{m['required']}  "
              f"漏 {m['missing']}  多发 {m['extra']}  共发 {m['sent']}  整单全对 {m['exact']}/{len(targets)}")
    print(f"候选组合 {len(decisions) * len(MASKS)}  误拦应收的组合 {len(losses)}")
    require(not losses, f"lost proposed work (activity/order, proposed, lost): {losses}")
    require(not totals(final, targets)["missing"], "missing required delivery")
    return previous, final, reasons


def paired(previous, final, reasons, targets):
    names = sorted({name for name, _ in targets})
    for first, why in [(1, DONE), (3, HANDOFF)]:
        passed = []
        for name in names:
            a, b = (name, first), (name, first + 1)
            require(len(targets[a]) == 1 and targets[b] - targets[a], "invalid contrast")
            if (why in reasons[a].values() and previous[a] != targets[a] == final[a]
                    and previous[b] == targets[b] == final[b]):
                passed.append(name)
        other = [(name, n) for (name, n), removed in reasons.items()
                 for reason in removed.values() if n > 4 and why == reason]
        print(f"{why}  改对且保住另一端 {len(passed)}/{len(names)} 对  {'、'.join(passed)}")
        print(f"  成对题外少发 {len(other)} 份  " + "、".join(f"{s}/{n}" for s, n in other))
        require(len(passed) >= 4 and other, "insufficient coverage: " + why)


def main():
    original = history()
    streams = read_locked("messages.json")
    decisions = predict(streams, original)
    targets = references(read_locked("targets.json"))
    previous, final, reasons = compare(decisions, targets)
    paired(previous, final, reasons, targets)
    for s in streams:
        remaining = [str(n) for n in range(1, 13) if final[s["name"], n] != targets[s["name"], n]]
        print(f"  {s['name']}  仍错单号  " + ("、".join(remaining) or "无"))


if __name__ == "__main__":
    main()
