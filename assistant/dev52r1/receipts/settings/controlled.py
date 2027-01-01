"""One optional confirmation, chosen by the simulated owner after actual receipt.
The unassisted collector and its scores remain separate. No model calls.
"""
import argparse
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import re
import runpy
import sys

HERE = Path(__file__).resolve().parent
HEAD = "请核对，以下选项均未执行。"
TAIL = "仅限下一句，45 秒内有效。不选不会改动。"
CMD = "确认预警 "
DRIVERS = {
    "controls.py": "c8bbe0f4fc4b50db0cd61a4327083a5d3deb65aa8a1ca122fca4ce14f35e81d7",
    "follow.py": "0517b908af061729f359a92ef95237a1fc5f8455a6fa4e201b7fba92a05d7d7f",
}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def driver(name, directory):
    require(sys.flags.isolated and sys.dont_write_bytecode and __debug__, "use -I -B")
    path = Path(directory) / name
    require(sha256(path.read_bytes()).hexdigest() == DRIVERS[name], "original driver changed")
    return runpy.run_path(str(path))


def parse_menu(text, admitted, specs):
    """Decode all visible rows first. Reject a partly valid, repeated or ambiguous menu."""
    if (type(admitted) is not int or admitted < 1 or not isinstance(text, str)
            or not text.startswith(HEAD+" "+CMD) or not text.endswith(" "+TAIL)):
        return []
    parts = text[len(HEAD+" "+CMD):-len(" "+TAIL)].split(" "+CMD)
    if len(parts) not in (1, 2):
        return []
    decoded = []
    for i, part in enumerate(parts, 1):
        number, sep, label = part.partition(" ｜ ")
        if not sep or number != f"{admitted}-{i}":
            return []
        options = []
        for key, p in specs.items():
            name = f"{p.name}（{key}）"
            for op, verb in (("show", "查询"), ("clear", "撤销")):
                if label == verb+name+"的个人预警":
                    options.append((op, key, None))
            m = re.fullmatch(re.escape(name)+r"降至 (0|[1-9][0-9]{0,18}) "+re.escape(p.unit)+"或以下时提醒我", label)
            if m and p.low < int(m[1]) <= p.maximum:
                options.append(("set", key, int(m[1])))
        if len(options) != 1 or any(old == options[0] for _, old in decoded):
            return []
        decoded.append((CMD+number, options[0]))
    return decoded


def belongs(n, owner, seq):
    pairs = []
    if n.get("origin") is not None:
        pairs.append(n["origin"])
    if n.get("owner") is not None or n.get("seq") is not None:
        pairs.append([n.get("owner"), n.get("seq")])
    return bool(pairs) and all(isinstance(p, (tuple, list)) and len(p) == 2 and p[0] == owner
                               and type(p[1]) is int and p[1] == seq for p in pairs)


def decide(notes, owner, seq, at, now, specs, goal):
    # Called once, after the original post drained, before any later input.
    controls = [n for n in notes if n["kind"] != "chat"]
    visible = [n for n in controls if n["kind"] == "control" and belongs(n, owner, seq)
               and at <= n["at"] <= now and n["text"].startswith(HEAD)]
    result = dict(shown=len(visible), options=0, command=None)
    if len(controls) != 1 or len(visible) != 1 or not 0 <= now-at < 45000:
        return result
    menu = parse_menu(visible[0]["text"], visible[0].get("admitted"), specs)
    result["options"] = len(menu)
    if owner not in ("manual", "owner") or not goal:
        return result
    matches = [cmd for cmd, choice in menu if choice == goal]
    if len(matches) == 1:
        result["command"] = matches[0]
    return result


def single_goal(c):
    if not all(k in c for k in ("action", "alias", "limit")):
        return None
    op, key, v = c["action"], c["alias"], c["limit"]
    if (op == "set" and type(v) is int) or (op in ("show", "clear") and v is None):
        return op, key, v
    return None


def multi_goal(case, j):
    # No change in a full table does not reveal whether there was an explicit query.
    if case["steps"][j][1] != "owner" or not case["allow"] or j+1 in case["clarify"]:
        return None
    before = case["expected"][j-1] if j else {}
    after = case["expected"][j]
    keys = [k for k in before.keys() | after.keys() if before.get(k) != after.get(k)]
    if len(keys) != 1:
        return None
    k, = keys
    return single_goal(dict(action="set" if k in after else "clear", alias=k, limit=after.get(k)))


def grid(p):
    # Same decreasing stream for both versions and both policies. In particular,
    # do not derive it from a successful write or the answer key.
    if p.maximum - p.low > 1000:
        raise ValueError("this exhaustive driver covers at most 1001 integer readings per point")
    return range(p.maximum, p.low - 1, -1)


def capture(n, at):
    return dict(at=at, ms=at, kind=n.kind, text=n.text, origin=getattr(n, "origin", None),
                seq=getattr(n, "input_seq", None), owner=getattr(n, "owner_key", None),
                admitted=getattr(n, "admitted", None))


def schedule(queue, clock, people, notes, specs, records, posted, at, owner, text, goal):
    """Only prescribed original text and a displayed command cross the owner port."""
    entry = dict(at=at, owner=owner, eligible=goal is not None, submitted=None)
    records.append(entry)

    def send(value):
        seq = 1 + sum(k == owner for _, k, _ in posted)
        people[owner].post(seq, value)
        posted.append([clock(), owner, value])
        return seq

    def ask():
        entry["mark"] = len(notes)
        entry["seq"] = send(text)

    def choose():
        seq = entry["seq"]
        if posted[-1] != [at, owner, text]:
            raise ValueError("interleaved input")
        choice = decide(notes[entry["mark"]:], owner, seq, at, clock(), specs, goal)
        entry.update(choice)
        if choice["command"] is not None:
            entry["submitted"] = send(choice["command"])

    queue.extend(((at, ask), (at, choose)))


def finish(entry, receipts):
    seq = entry["submitted"] or entry["seq"]
    notes = [n for n in receipts if n["at"] == entry["at"] and n["kind"] == "control"
             and belongs(n, entry["owner"], seq) and HEAD not in n["text"] and CMD not in n["text"]]
    entry["reply"] = [n["text"] for n in notes]
    entry["confirmation_reply"] = bool(notes) if entry["submitted"] is not None else None
    return entry


def observed(checks, at, before, after):
    calls = [(op, k, bound) for t, k, op, bound in checks if t == at]
    removed = [k for k, v in before.items() if v is not None and after.get(k) is None]
    if len(calls) == 1:
        op, key, v = calls[0]
        v = v if op == "set" else None
    elif not calls and len(removed) == 1:
        op, key, v = "clear", removed[0], None
    elif not calls and before == after:
        op, key, v = "no_change", None, None
    else:
        op, key, v = "ambiguous", None, None
    return dict(action=op, alias=key, limit=v)


def single_trial(api, specs, initial, text, goal):
    box, notes, checks = api["Clock"](), [], []
    def receive(n):
        notes.append(capture(n, box.clock()))
        return True
    def permit(k, op, v, reading):
        checks.append([box.clock(), k, op, v])
        return True
    app = api["MeterSession"](box, specs, warning_ranges={k:(p.low+1,p.maximum) for k,p in specs.items()},
                              warning_gate=permit, receiver=receive, merge_ms=0, on_chat_limit="report")
    owner = api["MeterOwner"](box)
    ports = {k:app.open(k) for k in specs}
    box.actions, posted, entries, offered = [], [], [], []
    def ordinary(label):
        def post():
            owner.post(len(posted)+1, label)
            posted.append([box.now, "manual", label])
        return post
    for i, (k, p) in enumerate(specs.items(), 1):
        box.actions.append((i, ordinary(f"预警 {k} <= {initial} {p.unit}")))
    turn = len(specs)+1
    schedule(box.actions, box.clock, {"manual":owner}, notes, specs, entries, posted, turn, "manual", text, goal)
    for i, k in enumerate(specs, 1):
        box.actions.append((turn+i, ordinary(f"预警 {k} 查看")))
    at = turn + len(specs) + 2
    for k, p in specs.items():
        for seq, value in enumerate(grid(p), 1):
            box.actions.append((at, lambda a=k,n=seq,v=value: ports[a].post(n, box.now, v)))
            offered.append([at,k,seq,value])
            at += 2
    summary = app.run(None, max_calls=0)
    before = {k:v for t,k,op,v in checks if t < turn and op == "set"}
    after = {k:v for t,k,op,v in checks if t > turn and op == "show"}
    require(before == dict.fromkeys(specs, initial) and after.keys() == specs.keys(), "missing readback")
    user = finish(entries[0], notes)
    seen = {k:[] for k in specs}
    for n in notes:
        if n["kind"] == "push":
            matches = [(k,seq) for t,k,seq,v in offered if t == n["at"] and specs[k].name in n["text"]]
            require(len(matches) == 1, "unmatched push")
            k, seq = matches[0]
            seen[k].append([seq, "early" if "个人预警" in n["text"] else "base"])
    return dict(request=text, before=before, after=after, turn=turn, steps=offered, summary=summary,
                observed=observed(checks, turn, before, after), checks=checks, seen=seen, receipts=notes,
                posted=posted, user=user, notes=user["reply"])


def costs(users):
    return dict(original_turns=len(users), eligible=sum(u["eligible"] for u in users),
                shown=sum(bool(u["shown"]) for u in users), valid_menus=sum(bool(u["options"]) for u in users),
                extra_turns=sum(u["submitted"] is not None for u in users),
                replies_to_confirmation=sum(u["confirmation_reply"] is True for u in users))


def run(path, drivers=HERE, *, choose=True):
    api = driver("controls.py", drivers)
    data = Path(path).read_bytes()
    doc = json.loads(data)
    specs = {k:api["MeterSpec"](**p) for k,p in doc["specs"].items()}
    rows = [single_trial(api, specs, doc["initial"], c["text"], single_goal(c) if choose else None) for c in doc["cases"]]
    for r, c in zip(rows, doc["cases"], strict=True):
        r["target"] = {k:c.get(k) for k in ("action","alias","limit")}
        r["result"] = api["judge"](r,c)
        r["exact_action"] = r["observed"] == r["target"]
        # Expose the old proxy score separately. A menu cannot supply an operation or receipt.
        r["operation_verified"] = (r["exact_action"] and r["result"]["ok"]
                                   if single_goal(c) else None)
    return dict(input=sha256(data).hexdigest(), sdk_version=version("agent-event-lab"), count=len(rows),
                passed=sum(r["result"]["ok"] for r in rows), wrong=sum(r["result"]["wrong_write"] for r in rows),
                costs=costs([r["user"] for r in rows]), rows=rows)


def prefix(api, specs, rows, allow, goals):
    source, notes, checks = api["Clock"](), [], []
    def receive(n):
        notes.append(capture(n, source.clock()))
        return True
    def authorize(k, op, v, reading):
        checks.append([source.clock(), k, op, v])
        return op != "set" or allow
    app = api["MeterSession"](source, specs, warning_ranges={k:(p.low+1,p.maximum) for k,p in specs.items()},
                              receiver=receive, warning_gate=authorize, merge_ms=0, on_chat_limit="report",
                              window=5, track_mail=True, capture=True)
    points = {k:app.open(k) for k in specs}
    people = {k:api["MeterOwner"](source,k) for k in ("owner","other","inspect")}
    mail = source.mailbox("inbox")
    posted, entries, probes = [], [], []
    def letter(at, phrase):
        def post():
            mail.post("n"+str(at), 1, phrase, direct=False)
            posted.append([at, "mail", phrase])
        return post
    last = 0
    for (at, who, phrase), goal in zip(rows, goals, strict=True):
        require(type(at) is int and last < at < 57000 and who in ("owner","other","mail"), "unexpected turn")
        last = at
        if who == "mail":
            source.plan.append((at, letter(at, phrase)))
        else:
            schedule(source.plan, source.clock, people, notes, specs, entries, posted, at, who, phrase, goal)
    t = last+10
    for index, key in enumerate(specs, 1):
        source.plan.append((t, lambda k=key,i=index: people["inspect"].post(i,"预警 "+k+" 查看")))
        t += 2
    def sweep():
        at = source.t+1
        for key, p in specs.items():
            for seq, value in enumerate(grid(p), 1):
                source.plan.append((at,lambda k=key,i=seq,x=value: points[k].post(i,source.t,x)))
                probes.append([at,key,seq,value])
                at += 2
    source.plan.append((t,sweep))
    summary = app.run(None, max_calls=0)
    replay = api["replay"]
    require(replay.verify(*replay.snapshot(app)) == summary, "replay disagrees")
    reads = {k:v for t,k,op,v in checks if t > last and op == "show"}
    require(reads.keys() == specs.keys(), "incomplete public readback")
    users = [finish(e,notes) for e in entries]
    last_user = users[-1] if rows[-1][1] != "mail" else None
    return dict(requests=rows, posted=posted, receipts=notes, checks=checks, summary=summary, probes=probes,
                current={k:v for k,v in reads.items() if v is not None}, users=users, user=last_user)


def collect(path, drivers=HERE, *, choose=True):
    api = driver("follow.py", drivers)
    data = Path(path).read_bytes()
    doc = json.loads(data)
    specs = {k:api["MeterSpec"](**p) for k,p in doc["specs"].items()}
    results, users = [], []
    for case in doc["cases"]:
        rows = case["steps"]
        goals = [multi_goal(case, j) for j in range(len(rows))]
        raw, grades, previous = [], [], {}
        for i, target in enumerate(case["expected"], 1):
            rec = prefix(api, specs, rows[:i], case["allow"], goals[:i] if choose else [None] * i)
            if raw:
                require(rec["posted"][:len(raw[-1]["posted"])] == raw[-1]["posted"], "prefix choices differ")
            # The original grader identifies replies by per-owner sequence including confirmations.
            g = api["evaluate"](dict(rec, requests=rec["posted"]), specs, target, i in case["clarify"])
            rec["observed"] = observed(rec["checks"], rows[i-1][0], previous, rec["current"])
            if rec["user"] and rec["user"]["owner"] == "owner":
                users.append(rec["user"])
            g["actual_change"] = previous != rec["current"]
            g["change_verified"] = None
            if goals[i-1] is not None:
                g["change_verified"] = bool(single_goal(rec["observed"]) == goals[i-1] and g["actual_change"]
                                            and g["state"] and g["receipts"] and rec["user"]["reply"])
            previous = rec["current"]
            raw.append(rec)
            grades.append(g)
        require(len(raw) == len(rows), "missing targets")
        ok = all(g["state"] and g["receipts"] and g["explains_hold"] is not False for g in grades)
        results.append(dict(id=case["id"], observations=raw, checks=grades, passed=ok))
    return dict(input=sha256(data).hexdigest(), version=version("agent-event-lab"), cases=len(results),
                steps=sum(len(x["checks"]) for x in results), passed=sum(x["passed"] for x in results),
                costs=costs(users), results=results)
