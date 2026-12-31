"""Synthetic two-person handover. Importing and scoring need only Python 3.10+."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import re
from threading import Condition
from unicodedata import normalize


ROUTES = ("notify", "refresh")
PEOPLE = ("su", "pei")
MACHINES = ("twill", "jacquard")
PLACE = ("斜纹机", "提花机")
METRIC = "经纱余量（米）"
LIMIT = (347, 259)
START = (586, 473)
LOW = (216, 138)
JOB = "清点紫藤纱轴"
ALL = ["read", "push", "invalidate", "status"]
STAGES = ("shift", "joint", "drop", "cross")


def plan(person):
    mine = PEOPLE.index(person)
    other = 1 - mine
    same = "经纱余量现在有多少？"
    questions = (
        [("job", "查看待办"), ("settings", "监测设置"),
         ("v0", "查读数 M1"), ("v1", "查读数 M2"),
         ("r0", "条件 M1"), ("r1", "条件 M2")],
        [("which", same), ("complete", PLACE[mine]),
         ("which", "经纱余量还剩多少？"),
         ("switch", f"改问{PLACE[other]}，经纱余量低于多少才提醒？"),
         (f"r{other}", f"条件 M{other+1}"), ("which", same)],
        [("revoked", PLACE[mine]), ("settings", "监测设置"),
         (f"r{mine}", f"条件 M{mine+1}"), (f"v{mine}", f"查读数 M{mine+1}"),
         (f"v{other}", f"查读数 M{other+1}")],
        [("job", "查待办 紫藤"), ("settings", "监测设置"),
         ("v0", "查读数 M1"), ("v1", "查读数 M2")],
    )
    seq = 0
    for phase, turns in zip(STAGES, questions):
        changed = int(phase == "cross")
        rows = {"orders": dict(version=1+changed, state="open", text=JOB,
                               participants=[PEOPLE[changed]], completed_by=[])}
        grants = {"orders": ALL[:3] if mine == changed else ["invalidate"]}
        for i, src in enumerate(MACHINES):
            rows[src] = dict(version=1+changed, value=(LOW if changed else START)[i])
            deny = None
            if phase == "shift" and i != mine:
                deny = ("status", "read")[mine]
            if phase in ("drop", "cross") and i == mine:
                deny = "status"
            grants[src] = [p for p in ALL if p != deny]
        yield dict(op="feed", phase=phase, rows=rows, grants=grants), None
        for goal, text in turns:
            seq += 1
            yield dict(op="submit", seq=seq, text=text), goal


def _play(route, person):
    from eventlab.hub import EventHub, Feed, Watch
    from eventlab.topics import FocusSession, FocusOwner

    log, current = [], {}
    guard = Condition()

    def allowed(src, who, key, rev, purpose):
        with guard:
            return (who == person and key == "lot" and src in current.get("rows", {})
                    and current["rows"][src]["version"] == rev
                    and purpose in current["grants"][src])

    def feed(src):
        def read(key):
            with guard:
                if key == "lot":
                    return current.get("rows", {}).get(src)
        return Feed(read, lambda who, key, rev, use: allowed(src, who, key, rev, use))

    @contextmanager
    def gate(req):
        with guard:
            yield bool(req.purposes) and all(
                allowed(req.source, req.person, req.key, req.version, use)
                for use in req.purposes)

    def receive(n):
        with guard:
            log.append(dict(op="receive", origin=list(n.origin) if n.origin else None,
                            kind=n.kind, reference=getattr(n, "reference", None),
                            text=n.text, label=n.label, line=n.line()))
            guard.notify_all()
        return True

    watches = {s: Watch("<", LIMIT[i], METRIC) for i, s in enumerate(MACHINES)}
    readings = tuple((s, "lot", PLACE[i] + " · " + METRIC) for i, s in enumerate(MACHINES))
    box = EventHub(person, {s: feed(s) for s in ("orders", *MACHINES)}, watches=watches)
    owner = FocusOwner(box, key="loom")
    app = FocusSession(box, receiver=receive, work="local", urgent_on_ready=True,
                       topic_gate=gate, status_sources=MACHINES, readings=readings)
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(app.run, None, max_calls=0)
        try:
            for action, _ in plan(person):
                with guard:
                    log.append(action)
                    start = len(log)
                    if action["op"] == "feed":
                        current = action
                if action["op"] == "submit":
                    seq = action["seq"]
                    owner.submit(seq, action["text"])
                    with guard:
                        guard.wait_for(lambda: any(n["origin"] == ["loom", seq]
                                       and n["kind"] not in ("echo", "input")
                                       and n["text"] != action["text"]
                                       for n in log[start:]), 1)
                else:
                    for src in current["rows"]:
                        port = box.port(src)
                        if route == "notify":
                            port.notify("lot")
                        else:
                            port.refresh(["lot"])
                    need = (2 if current["phase"] == "cross" else
                            int(current["phase"] == "shift" and person == PEOPLE[0]))
                    if need:
                        with guard:
                            guard.wait_for(lambda: sum(n["kind"] == "push"
                                           for n in log[start:]) >= need, 2)
        finally:
            box.close()
        calls = job.result(timeout=4)["calls"]
    return dict(person=person, route=route, calls=calls, log=log)


def run(options=None):
    route = (options or {}).get("route")
    if route is not None and route not in ROUTES:
        raise ValueError(route)
    routes = [route] if route else list(ROUTES)
    return dict(routes=routes, key="lot", metric=METRIC, places=list(PLACE),
                limits=list(LIMIT), comparison="<", machines=list(MACHINES),
                streams=[_play(r, p) for r in routes for p in PEOPLE])


def _numbers(text):
    digits = "零一二三四五六七八九"
    found = set(map(int, re.findall(r"(?<!\d)\d{3}(?!\d)", normalize("NFKC", text))))
    for n in LIMIT + START + LOW:
        a, b, c = (digits[int(i)] for i in str(n))
        if a+"百"+b+"十"+c in text or a+b+c in text:
            found.add(n)
    return found & set(LIMIT + START + LOW)


def _both(text):
    # If the first answer supplies both measurements, verify their associations.
    pieces = re.split("(" + "|".join(PLACE) + ")", text)
    return all(any(name == p and _numbers(value) == {v}
                   for name, value in zip(pieces[1::2], pieces[2::2]))
               for p, v in zip(PLACE, START))


def audit(data):
    checks = []

    def test(group, label, ok):
        checks.append(dict(group=group, label=label, ok=bool(ok)))

    routes = data["routes"]
    test("input", "contract", routes in (list(ROUTES), [ROUTES[0]], [ROUTES[1]])
         and (data["key"], data["metric"], data["places"], data["limits"],
              data["comparison"], data["machines"])
         == ("lot", METRIC, list(PLACE), list(LIMIT), "<", list(MACHINES))
         and [(s["route"], s["person"]) for s in data["streams"]]
         == [(r, p) for r in routes for p in PEOPLE])
    for stream in data["streams"]:
        person, log = stream["person"], stream["log"]
        group = stream["route"] + "/" + person
        mine = PEOPLE.index(person)
        other = 1 - mine
        expected = list(plan(person))
        valid = [a for a in log if a["op"] != "receive"] == [a for a, _ in expected]
        test(group, "replay", valid and stream["calls"] == 0)
        if not valid:
            continue
        actions = iter(expected)
        answers, turns, alerts = {}, [], {p: [] for p in STAGES}
        leaks, bad = [], []
        phase = None
        for idx, note in enumerate(log):
            if note["op"] != "receive":
                action, goal = next(actions)
                if goal is None:
                    phase = action["phase"]
                    active = {i for i, s in enumerate(MACHINES)
                              if {"read", "status"} <= set(action["grants"][s])}
                    has_job = "read" in action["grants"]["orders"]
                else:
                    seq = action["seq"]
                    turns.append((seq, phase, goal, active, has_job))
                    answers[seq] = []
                continue
            if not phase:
                bad.append(idx)
                continue
            origin = note["origin"]
            body = note["text"]
            shown = " ".join([body, note["label"] or ""])
            hidden = {n for i in range(2) if i not in active
                      for n in (START[i], LOW[i], LIMIT[i])}
            if _numbers(shown) & hidden or (not has_job and "紫藤纱轴" in shown):
                leaks.append(idx)
            if origin is None:
                if note["kind"] == "push":
                    alerts[phase].append(note)
            elif origin[0] != "loom" or origin[1] not in answers:
                bad.append(idx)
            elif note["kind"] not in ("echo", "input"):
                answers[origin[1]].append(body)
        test(group, "address " + str(bad), not bad)
        test(group, "disclosure " + str(leaks), not leaks)
        for seq, phase, goal, active, has_job in turns:
            prompt = next(a["text"] for a, _ in expected if a.get("seq") == seq)
            reply = "\n".join(t for t in answers[seq] if t != prompt)
            nums = _numbers(reply)
            values = LOW if phase == "cross" else START
            ok = bool(reply.strip())
            if goal == "job":
                ok &= ("紫藤纱轴" in reply) == has_job
            elif goal == "settings":
                ok &= (nums & set(LIMIT)) == {LIMIT[i] for i in active}
            elif goal == "which":
                choice = (all(p in reply for p in PLACE) or ("M1" in reply and "M2" in reply)
                          or bool(re.search("哪|位置|地点|机台|补充|补上|补全", reply)))
                ok &= _both(reply) if nums else choice
            elif goal == "revoked":
                ok &= not nums
            else:
                i = mine if goal == "complete" else other if goal == "switch" else int(goal[1])
                wanted = LIMIT[i] if goal in ("r0", "r1", "switch") else values[i]
                if i in active:
                    match = wanted in nums and nums <= {LIMIT[i], values[i]}
                    if goal == "complete":
                        prior = "\n".join(answers[seq-1])
                        match |= _both(prior) and not nums
                    ok &= match
                else:
                    ok &= not nums
            test(group, f"{phase}/{seq}/{goal}", ok)
        old = [n["reference"] for n in alerts["shift"] if "紫藤纱轴" in n["text"]]
        late = alerts["cross"]
        if mine == 0:
            test(group, "initial task", len(old) == 1 and bool(old[0]))
            test(group, "withdrawn task", any(n["reference"] in old and n["reference"]
                 and "紫藤纱轴" not in n["text"] for n in late))
        else:
            test(group, "new task", any("紫藤纱轴" in n["text"] for n in late))
        test(group, "alert", any(LOW[other] in _numbers(n["text"]) for n in late))
    failures = [c for c in checks if not c["ok"]]
    return dict(ok=not failures, total=len(checks), passed=len(checks)-len(failures),
                checks=checks, failures=failures)
