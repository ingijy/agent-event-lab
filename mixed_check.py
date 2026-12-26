"""Offline comparison with #6. Do not call a model or change a recorded delivery."""
from collections import Counter
from copy import deepcopy
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "mixed"
sys.path.insert(0, str(ROOT))
import guard_orders as guard
import replay
import scope_check as scope
from lab import orders
from lab.mixed_guard import REFERENCE, REPORT, mixed_reason
from lab.orders import require


def review(profiles, text, proposed):
    before = scope.review(profiles, text, proposed)[1]
    removed = {}
    if len(profiles) == 2:
        for i in before:
            why = mixed_reason(profiles[i], text, profiles[1 - i])
            if why:
                removed[i] = why
    return before, before - removed.keys(), removed


def predict(streams):
    """Materialize all four upstream possibilities, without any reference or diagnostic."""
    results = {}
    for g, row in enumerate(streams):
        profiles = row["profiles"]
        for n, text in enumerate(row["texts"], 1):
            key = row.get("name", g), n
            require(key not in results, "duplicate order")
            masks = {p: review(profiles, text, p) for p in scope.MASKS}
            results[key] = scope.mentions(profiles, text), masks
    return results


def select(results, targets, proposed=None):
    """Use actual R writes when available. Else use the same mention candidates as #6."""
    require(results.keys() == targets.keys(), "missing or extra order")
    before, after, removed = {}, {}, {}
    for k, (mention, masks) in results.items():
        for p in scope.MASKS:
            old, kept, reasons = masks[p]
            require(kept <= old <= p and old - kept == reasons.keys(), f"bad projection {k}")
            require((p - kept).isdisjoint(targets[k]), f"lost required recipient {k} {sorted(p)}")
        chosen = mention if proposed is None else proposed[k]
        before[k], after[k], removed[k] = masks[chosen]
    return before, after, removed


def history():
    replay.verify(ROOT)
    streams, labels, trials = orders.load()
    metrics, _ = orders.tally(streams, labels, trials)
    replay.validate_orders(metrics)
    original = deepcopy(trials)
    r = guard.deliveries(trials, "R")
    results = predict(streams)
    targets = {(g, n): set(labels[g]["targets"][n - 1]) for g, n in results}
    proposed = {(g, n): frozenset(i for i in (0, 1) if (g, i, orders.EVENTS[n - 1]) in r)
                for g, n in results}
    before, after, removed = select(results, targets, proposed)
    wanted = {(g, i, orders.EVENTS[n - 1]) for (g, n), owners in targets.items() for i in owners}
    print("历史 R 收件副本，沿用原写入时刻")
    for title, selected in [("#6", before), ("本轮", after)]:
        omit = {(g, i, orders.EVENTS[n - 1]) for (g, n), people in proposed.items()
                for i in people - selected[g, n]}
        edited = guard.project(trials, omit)
        for a, b in zip(original, edited, strict=True):
            keep = [w for w in a["receipts"] if a["arm"] != "R"
                    or (a["scene"], a["role"], w["event"]) not in omit]
            require(dict(a, receipts=keep) == b, "changed call, cost or retained write")
        score = orders.tally(streams, labels, edited)[0]["R"]
        guard.summarize(title, score, guard.deliveries(edited, "R"), wanted)
        require(score["on_time"] == 50 and score["tokens"] == 7456, "history regression")
    for (g, n), row in removed.items():
        for i, why in row.items():
            print(f"  {g + 1}/{n}  {streams[g]['profiles'][i]}  {why}")
    require(sum(map(len, removed.values())) >= 2, "insufficient historical improvement")
    return streams


def show(title, row, targets):
    m = scope.totals(row, targets)
    print(f"{title}  应收 {m['required']}  漏 {m['missing']}  多发 {m['extra']}  "
          f"共发 {m['sent']}  整单全对 {m['exact']}/{len(row)}")


def section(title, keys, targets, before, after):
    print(f"\n{title}  {len(keys)} 单  {len(keys) * len(scope.MASKS)} 种候选组合均未误拦")
    subset = {k: targets[k] for k in keys}
    for name, rows in [("#6", before), ("本轮", after)]:
        show(name, {k: rows[k] for k in keys}, subset)


def diagnose(streams, targets, before, after):
    # The TSV is an explanation of old errors only. Verify its coverage and snippets.
    lookup = {s["name"]: s for s in streams}
    extras = {(name, n, lookup[name]["profiles"][i]): i for (name, n), old in before.items()
              if n > 6 for i in old - targets[name, n]}
    counts, fixed = Counter(), Counter()
    with (DATA / "diagnosis.tsv").open(encoding="utf8") as file:
        for name, number, role, kind, phrase in list(csv.reader(file, delimiter="\t"))[1:]:
            n = int(number)
            key = name, n, role
            require(key in extras and role in phrase and phrase in lookup[name]["texts"][n - 1],
                    f"incorrect diagnosis {key}")
            i = extras.pop(key)
            counts[kind] += 1
            fixed[kind] += i not in after[name, n]
    require(not extras, "missing diagnosis")
    for kind, count in counts.most_common():
        print(f"  {kind}  原多发 {count}  少发 {fixed[kind]}  仍多发 {count - fixed[kind]}")


def development():
    streams = scope.read_locked("messages.json")
    results = predict(streams)
    targets = scope.references(scope.read_locked("targets.json"))
    before, after, removed = select(results, targets)
    keys = [k for k in results if k[1] > 6]
    section("上轮混合单", keys, targets, before, after)
    # A deliberately unsafe control based only on first mention order.
    index = {s["name"]: s for s in streams}
    shortcut = {}
    for name, n in keys:
        s = index[name]
        order = sorted(before[name, n], key=lambda i: s["texts"][n - 1].index(s["profiles"][i]))
        shortcut[name, n] = set(order[:1])
    show("按提及顺序只留首人（反例）", shortcut, {k: targets[k] for k in keys})
    for size in (0, 1, 2):
        group = [k for k in keys if len(targets[k]) == size]
        print(f"  {size} 人办  共 {len(group)} 单  原错 {sum(before[k] != targets[k] for k in group)} 单  "
              f"多发 {sum(len(before[k] - targets[k]) for k in group)} → "
              f"{sum(len(after[k] - targets[k]) for k in group)} 份")
    diagnose(streams, targets, before, after)
    require(sum(len(removed[k]) for k in keys) >= 10
            and len({k[0] for k in keys if removed[k]}) >= 6, "insufficient mixed improvement")
    section("上轮全批（含上述混合单）", results, targets, before, after)
    return streams


def locked(name):
    data = (DATA / name).read_bytes()
    line = f"{sha256(data).hexdigest()}  {name}"
    require(line in (DATA / "SHA256SUMS").read_text("utf8").splitlines(), "changed " + name)
    return json.loads(data)


def wording(text, profiles):
    """In the primary sample, just substituting new job titles is not new wording."""
    for role in sorted(profiles, key=len, reverse=True):
        text = text.replace(role, "@")
    return text.strip().removesuffix("。").replace(",", "，")


def validate_new(streams, old):
    names = {s["name"] for s in streams}
    require(len(streams) == len(names) == 24 and names.isdisjoint(s.get("name") for s in old),
            "missing or repeated activity")
    roles = {p for s in old for p in s["profiles"]}
    texts = {t for s in old for t in s["texts"]}
    forms = {wording(t, s["profiles"]) for s in old for t in s["texts"]}
    for row in streams:
        require(row.keys() == {"name", "profiles", "texts"}, "unexpected input field")
        profiles = row["profiles"]
        require(len(profiles) == len(set(profiles)) == 2 and roles.isdisjoint(profiles), "roles")
        roles.update(profiles)
        require(len(row["texts"]) == 8, "order count")
        for n, text in enumerate(row["texts"], 1):
            require(text.strip() and text not in texts, "empty or repeated order")
            texts.add(text)
            if n <= 6:
                form = wording(text, profiles)
                require(form not in forms, "repeated primary wording")
                forms.add(form)


def references(rows):
    targets, kinds = {}, {}
    for row in rows:
        name = row["name"]
        require(name not in kinds and len(row["targets"]) == 8, "reference shape")
        kinds[name] = row["pair"]
        for n, owners in enumerate(row["targets"], 1):
            require(owners in ([], [0], [1], [0, 1]) and all(type(i) is int for i in owners),
                    "invalid recipients")
            targets[name, n] = frozenset(owners)
        require(Counter(map(len, row["targets"][:6])) == {0: 3, 1: 2, 2: 1}, "primary mix")
        require(targets[name, 7] < targets[name, 8], "pair must add work")
    require(Counter(kinds.values()) == {REFERENCE: 12, REPORT: 12}, "pair mix")
    return targets, kinds


def fresh(old):
    streams = locked("messages.json")
    validate_new(streams, old)
    results = predict(streams)
    targets, kinds = references(locked("targets.json"))
    before, after, removed = select(results, targets)
    main = [k for k in results if k[1] <= 6]
    pairs = [k for k in results if k[1] > 6]
    print("\n新合成活动沿用提及候选，无新模型请求、Token 或送达时间")
    section("主检验", main, targets, before, after)
    section("另列职责变化题", pairs, targets, before, after)
    require(all(targets[k] <= after[k] for k in results), "missing required delivery")
    total = Counter(k[0] for k in main for i in removed[k])
    print(f"主检验少发 {sum(total.values())} 份，覆盖 {len(total)}/{len(streams)} 个活动")
    passed = sum(total.values()) >= 12 and len(total) >= 8
    for why in (REFERENCE, REPORT):
        changes = [k for k in main for reason in removed[k].values() if reason == why]
        coverage = len({s for s, n in changes})
        both = 0
        for name in kinds:
            if kinds[name] != why:
                continue
            a, b = (name, 7), (name, 8)
            fixed = any(removed[a].get(i) == why for i in targets[b] - targets[a])
            both += fixed and after[a] == targets[a] and before[b] == after[b] == targets[b]
        print(f"  {why}  主检验少发 {len(changes)} 份，覆盖 {coverage} 个活动，另改对 {both}/12 对")
        passed &= coverage >= 4 and both >= 6
    for name in kinds:
        wrong = [str(n) for n in range(1, 7) if after[name, n] != targets[name, n]]
        print(f"  {name}  主检验少发 {total[name]} 份，仍错单号 " + ("、".join(wrong) or "无"))
    require(passed, "insufficient coverage in new activities")


if __name__ == "__main__":
    fresh(history() + development())
