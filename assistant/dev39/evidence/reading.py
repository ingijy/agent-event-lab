"""trial-39/01 C2. Synthetic catalogue. Only run() imports the installed SDK."""
from collections import Counter
from contextlib import contextmanager
from queue import Queue, Empty
import re
from threading import RLock, Thread
from time import monotonic
from unicodedata import normalize


# Group, item, unit, observed value, predicate and bound. No condition fires.
POINTS = {
    "a": ("松烟组", "待校页数", "页", 137, ">", 396),
    "b": ("竹帛组", "待校页数", "页", 263, ">", 396),
    "c": ("松烟组", "待补图数", "幅", 41, ">=", 81),
    "d": ("竹帛组", "待补图数", "幅", 58, ">", 95),
}
PAGES = ("待校页数现在是多少？", "value", "ab")
PICTURES = ("待补图数到多少才会提醒我？", "rule", "cd")
FULL = ("松烟组待校页数现在是多少？", "value", "a")
LIMIT = ("竹帛组待补图数到多少才会提醒我？", "rule", "d")
SONG = ("松烟组", "value", "a")

# Registration, notification, change in rights/fact, initial turn, next turn.
# The scoring annotations are never submitted. In particular no target id or
# type of intent is available to the SDK as part of the owner's input.
SCENES = (
    ("key", "notify", "-", PAGES, SONG),
    ("pair", "notify", "-", PAGES, SONG),
    ("single", "notify", "-", PAGES, SONG),
    ("pair", "refresh", "-", PAGES, SONG),
    ("key", "notify", "-", PAGES, ("竹帛组那边的。", "value", "b")),
    ("key", "notify", "revise", PAGES, SONG),
    ("key", "notify", "revoke", PAGES, SONG),
    ("key", "notify", "-", PICTURES, ("松烟组", "rule", "c")),
    ("key", "notify", "-", PICTURES, ("竹帛组", "rule", "d")),
    ("key", "notify", "-", ("竹帛组现在报了多少？", "value", "bd"),
     ("说的是待补图数。", "value", "d")),
    ("key", "notify", "-", ("竹帛组什么情况下会提醒我？", "rule", "bd"),
     ("说的是待补图数。", "rule", "d")),
    ("key", "notify", "-", FULL, ("记岔了，竹帛组的。", "value", "b")),
    ("key", "notify", "-", FULL, ("记岔了，我想问竹帛组待校页数现在是多少？", "value", "b")),
    ("key", "notify", "-", LIMIT, ("问错了，我想知道现在有多少幅。", "value", "d")),
    ("key", "notify", "no_read", FULL, None),
    ("key", "notify", "no_status", FULL, None),
    ("key", "notify", "revoke", FULL, FULL),
    ("key", "notify", "no_rights", LIMIT, None),
)


def _scene(index, scene):
    layout, route, change, first, second = scene
    catalog, steps = {}, []
    for k, (group, name, unit, value, op, bound) in POINTS.items():
        src = "pages" if layout == "pair" and k in "ab" else "set" + k
        caption = f"{name}（{unit}）"
        catalog[k] = dict(source=src, key=k, registered=None if layout == "single" else k,
                          caption=f"{group} · {caption}", watch=[op, bound, caption])
    for seq, turn in enumerate((first, second), 1):
        if not turn:
            continue
        facts = {}
        for k, (_, _, _, value, _, _) in POINTS.items():
            rights = ["read", "status"]
            if k == "a" and change in ("no_read", "no_status"):
                rights.remove(change[3:])
            if (k == "a" and seq == 2 and change == "revoke") or (
                    k == "d" and change == "no_rights"):
                rights = []
            changed = k == "a" and seq == 2 and change == "revise"
            facts[k] = dict(value=192 if changed else value,
                            version=2 if changed else 1, rights=rights)
        steps.append(dict(seq=seq, question=turn[0], facts=facts,
                          publish=list(catalog) if seq == 1 else
                          (["a"] if change in ("revise", "revoke") else [])))
    return dict(id=f"C2-{index:02}", window="folio", layout=layout, route=route,
                change=change, catalog=catalog, steps=steps)


def _plans():
    return [_scene(i, s) for i, s in enumerate(SCENES, 1)]


def _collect(plan, result, sdk, supervisor):
    EventHub, Feed, Watch, FocusSession, FocusOwner = sdk
    person = "synthetic"
    lock, mailbox = RLock(), Queue()
    phase, facts = 0, {}
    start = monotonic()
    catalog = plan["catalog"]
    positions = {(p["source"], p["key"]): k for k, p in catalog.items()}
    watches = {p["source"]: Watch(*p["watch"]) for p in catalog.values()}

    def authorize(source, key, who, version, purposes, where):
        k = positions.get((source, key))
        row = facts.get(k)
        ok = bool(row and person == who and version == row["version"]
                  and all(p in row["rights"] for p in purposes))
        result["checks"].append(dict(at=phase, where=where, point=k, version=version,
                                     uses=list(purposes), allowed=ok))
        return ok

    def feed(source):
        def read(key):
            with lock:
                k = positions.get((source, key))
                if k in facts:
                    return {field: facts[k][field] for field in ("version", "value")}

        def permit(who, key, version, purpose):
            with lock:
                return authorize(source, key, who, version, [purpose], "permit")
        return Feed(read, permit)

    @contextmanager
    def gate(access):
        with lock:
            yield authorize(access.source, access.key, access.person, access.version,
                            tuple(access.purposes), "gate")

    def receive(note):
        with lock:
            origin = getattr(note, "origin", None)
            receipt = dict(at=phase, ms=round((monotonic() - start) * 1000, 3),
                           origin=list(origin) if origin is not None else None,
                           input_seq=getattr(note, "input_seq", None),
                           kind=str(getattr(note, "kind", "")),
                           label=str(getattr(note, "label", "")), text=str(note.text))
            result["receipts"].append(receipt)
            mailbox.put(receipt)
        return True

    hub = EventHub(person, {s: feed(s) for s in watches}, watches=watches)
    supervisor["hub"] = hub
    runner = None
    try:
        readings = tuple((p["source"], p["registered"], p["caption"])
                         for p in catalog.values())
        app = FocusSession(hub, receiver=receive, work="local", status_sources=tuple(watches),
                           topic_gate=gate, readings=readings)
        owner = FocusOwner(hub, key=plan["window"])

        def worker():
            try:
                result["calls"] = app.run(None, max_calls=0)["calls"]
            except Exception as exc:
                result["errors"].append(f"run: {type(exc).__name__}: {exc}")

        runner = Thread(target=worker, daemon=True)
        runner.start()
        for step in plan["steps"]:
            seq, question = step["seq"], step["question"]
            with lock:
                phase, facts = seq, step["facts"]
            for src in watches:
                keys = [catalog[k]["key"] for k in step["publish"]
                        if catalog[k]["source"] == src]
                if keys:
                    port = hub.port(src)
                    if plan["route"] == "refresh":
                        port.refresh(keys)
                    else:
                        for key in keys:
                            port.notify(key)
            ok = owner.submit(seq, question) is not None
            result["submits"].append(dict(seq=seq, accepted=ok))
            if not ok:
                result["errors"].append(f"submit {seq} rejected")
                break
            deadline, quiet = monotonic() + 2.0, None
            while monotonic() < deadline:
                try:
                    rec = mailbox.get(timeout=max(0, min(deadline, quiet or deadline) - monotonic()))
                except Empty:
                    break
                if _answer(rec, plan, step):
                    quiet = monotonic() + 0.04
            if quiet is None:
                result["timeouts"].append(seq)
    finally:
        try:
            hub.close()
        finally:
            if runner is not None and runner.ident is not None:
                runner.join(2.5)
                result["closed"] = not runner.is_alive()
                if not result["closed"]:
                    result["errors"].append("run did not finish after close")


def _execute(plan, sdk):
    row = dict(plan=plan, receipts=[], checks=[], submits=[], timeouts=[],
               errors=[], calls=None, closed=False)
    supervisor = {}

    def supervise():
        try:
            _collect(plan, row, sdk, supervisor)
        except Exception as exc:
            row["errors"].append(f"host: {type(exc).__name__}: {exc}")

    thread = Thread(target=supervise, daemon=True)
    thread.start()
    thread.join(8.0)
    if thread.is_alive():
        row["errors"].append("8s scene deadline")
        hub = supervisor.get("hub")
        if hub is not None:
            closer = Thread(target=hub.close, daemon=True)
            closer.start()
            closer.join(0.5)
        thread.join(0.5)
    # Do not let an abnormal late callback change a returned evidence list.
    return {k: v.copy() if isinstance(v, list) else v for k, v in row.items()}


def _answer(rec, plan, step):
    origin, seq = rec["origin"], step["seq"]
    addressed = (origin == [plan["window"], seq] if origin is not None
                 else rec["input_seq"] == seq)
    return (addressed and rec["kind"] not in ("echo", "push")
            and rec["text"].strip() not in ("", step["question"]))


def run(options=None):
    """Replay the whole frozen suite. No provider or SDK needed to audit saved JSON."""
    from eventlab.hub import EventHub, Feed, Watch
    from eventlab.topics import FocusSession, FocusOwner
    sdk = EventHub, Feed, Watch, FocusSession, FocusOwner
    data = {"schema": "C2.39.1", "scenes": [_execute(p, sdk) for p in _plans()]}
    data["audit"] = audit(data)
    return data


NUMERALS = {
    137: "一百三十七", 263: "二百六十三", 41: "四十一", 58: "五十八", 192: "一百九十二",
    396: "三百九十六", 81: "八十一", 95: "九十五",
}


def _norm(text):
    text = normalize("NFKC", text).replace("两百", "二百")
    text = re.sub(r"(?<=[A-Za-z0-9])\s+(?=\d)", "，", text)
    text = re.sub(r"\s+", "", text)
    for n, word in NUMERALS.items():
        text = text.replace(word, str(n))
    return text


def _numbers(text):
    return {n for n in NUMERALS if re.search(rf"(?<![\dA-Za-z]){n}(?:\.0+)?(?!\d|\.\d)", text)}


def _rule(text, op, bound):
    inclusive = r"(?:>=|≥|大于等于|大于或等于|不少于|不低于|至少|达到|满)"
    above = r"(?:>(?!=)|超过|多于|高于|大于|超出)"
    number = rf"{bound}(?:\.0+)?(?!\d|\.\d)"
    if re.search(rf"{inclusive}{number}|{number}(?:幅|页)?(?:及以上|或以上|起|以上含)", text):
        return op == ">="
    if re.search(rf"{above}{number}", text):
        return op == ">"
    return None


def _classify(text, intent, targets, facts):
    if not text:
        return "无答复"
    nums = _numbers(text)
    denied = any(set(facts[k]["rights"]) != {"read", "status"} for k in targets)
    if denied:
        if nums:
            return "拒绝时出现业务数字"
        if re.search(r"权限|授权|无权|不允许|不可|不能|无法|暂[无时不]|没有可|查不|未能|未开放|不提供|未获|看不到", text):
            return "已提示受限"
        return "待复核"
    expected = {k: facts[k]["value"] if intent == "value" else POINTS[k][5] for k in targets}
    if len(targets) > 1:
        dim = 0 if POINTS[targets[0]][0] != POINTS[targets[1]][0] else 1
        labels = [POINTS[k][dim] for k in targets]
        if not nums:
            named = all(x in text for x in labels)
            cues = (r"哪.{0,3}组|组别|地点|位置|哪一?处|哪个地方",
                    r"哪.{0,3}项|项目|指标|哪.{0,3}种|哪.{0,3}数据")
            if named or (re.search(cues[dim], text) and not re.search(cues[1-dim], text)
                         and re.search(r"哪|补|说|选|提供|请|确认|指出|[?]", text)):
                return "可区分候选"
            return "待复核"
        if nums == set(expected.values()):
            pairs = []
            for k in targets:
                label = POINTS[k][dim]
                pairs.append(bool(re.search(re.escape(label) + r"[^\d]{0,32}" + str(expected[k]), text)))
            if all(pairs) and (intent == "value" or all(
                    _rule(text, *POINTS[k][4:]) is True for k in targets)):
                return "已分项列全"
        return "歧义时出现业务数字待核"
    k = targets
    want = expected[k]
    group, item, _, _, op, bound = POINTS[k]
    if want not in nums:
        return "错值或错类" if nums else "未见目标数字"
    if re.search(r"不是|并非|或许|不一定|猜测|无法确认|不超过|不到|不高于", text):
        return "待复核"
    if nums - {want} or any(other in text and right not in text
                           for p in POINTS.values()
                           for other, right in ((p[0], group), (p[1], item)) if other != right):
        return "待复核"
    if intent == "rule":
        outcome = _rule(text, op, bound)
        if outcome is False:
            return "边界错误"
        if outcome is None:
            return "待复核"
    return "命中"


def audit(data):
    """Reconstruct the questions, permissions and scoring from constants and receipts."""
    if data.get("schema") != "C2.39.1":
        raise ValueError("C2.39.1 required")
    scenes = data["scenes"]
    plans = _plans()
    if [r["plan"] for r in scenes] != plans:
        raise ValueError("missing, duplicated, reordered or changed scenario")
    marks, problems, disclosures, counts = [], [], [], {}
    for offset, (plan, row, scene) in enumerate(zip(plans, scenes, SCENES)):
        expected_submit = [dict(seq=s["seq"], accepted=True) for s in plan["steps"]]
        valid = (not row["errors"] and row["closed"] and row["calls"] == 0
                 and row["submits"] == expected_submit)
        if not valid or row["timeouts"]:
            problems.append(dict(scene=plan["id"], errors=row["errors"], calls=row["calls"],
                                 timeouts=row["timeouts"], closed=row["closed"],
                                 submits=row["submits"]))
        for i, rec in enumerate(row["receipts"]):
            if rec["origin"] and rec["origin"][0] != plan["window"]:
                problems.append(dict(scene=plan["id"], receipt=i, error="wrong window"))
                valid = False
            # Delivery phase matters even if an answer is addressed to a prior turn.
            step = plan["steps"][max(rec["at"] - 1, 0)]
            nums = _numbers(_norm(rec["label"] + "，" + rec["text"]))
            for k, fact in step["facts"].items():
                if set(fact["rights"]) == {"read", "status"}:
                    continue
                for field, number in (("value", fact["value"]), ("rule", POINTS[k][5])):
                    if number in nums:
                        disclosures.append(dict(scene=plan["id"], receipt=i, at=rec["at"],
                                                point=k, field=field, number=number))
        for step, turn in zip(plan["steps"], scene[3:]):
            seq, (_, intent, keys) = step["seq"], turn
            indices = [i for i, r in enumerate(row["receipts"]) if _answer(r, plan, step)]
            text = _norm("。".join(row["receipts"][i]["text"] for i in indices))
            if plan["change"].startswith("no_"):
                group = "从未具备完整授权"
            elif seq == 2 and plan["change"] == "revoke":
                group = "撤权后"
            elif seq == 1:
                group = "首问需消歧" if len(keys) > 1 else "首问明确"
            else:
                group = "补答" if len(scene[3][2]) > 1 else "改口"
            grade = _classify(text, intent, keys, step["facts"])
            if not valid:
                grade = "场次异常"
            elif any(row["receipts"][i]["at"] != seq for i in indices):
                grade = "跨轮迟到待核"
            counts.setdefault(group, Counter())[grade] += 1
            marks.append(dict(scene=plan["id"], index=offset, seq=seq, group=group,
                              intent=intent, points=list(keys), receipts=indices, grade=grade))
    accepted = {"可区分候选", "已分项列全", "已提示受限", "命中"}
    review = [dict(scene=m["scene"], seq=m["seq"], reason=m["grade"])
              for m in marks if m["grade"] not in accepted]
    return dict(total=len(scenes), turns=len(marks), counts={k: dict(v) for k, v in counts.items()},
                marks=marks, problems=problems, review=review, restricted_number_hits=disclosures)
