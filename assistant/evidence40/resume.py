"""C4 · public, live, offline receipt checks. audit() has no SDK dependency."""
import json
import re
from threading import Event, Thread
from time import perf_counter_ns, sleep
from unicodedata import normalize

CASES = ("resume", "repause", "urgent_idle", "urgent")
PERSON, WINDOW = "lin", "panel"
PAUSE, RESUME, QUERY = "暂停事项提醒", "恢复全部事项提醒", "事项设置"
DUE, LEAD = 560, 800
DENIED, LIVE, MOVED = "east/c", "west/b", "west/d"
OLD = {s + "/" + k: ("墨舟" if s == "east" else "竹鹭") + str(i)
       for s in ("east", "west") for i, k in enumerate("abcde", 1)}
WANTED = set(OLD) - {DENIED, LIVE}
RUSH = "速签琥珀"
REF = re.compile(r"(?<![A-Z0-9_])R\s*([1-9][0-9]*)(?![A-Z0-9_])"
                 r"(?:\s*[-–—~至到]\s*R?\s*([1-9][0-9]*)(?![A-Z0-9_]))?", re.I)
CHANGE = re.compile(r"更正|已变化|已变更|已改变|失效|无效|作废|撤回|撤销|收回|不再|勿按|勿用|停用|不要再|不可再|不能再|请勿|别再|以新.*为准")
BODY = re.compile(r"核对封签|墨舟|竹鹭|改稿松塔|秘密孔雀|zhao")
DETAIL = re.compile(r"已(?:被)?(?:取消|改派|办完|完成|转派)|取消了|改派给|转给了")


def _visible(note):
    return normalize("NFKC", note["label"] + " " + note["text"])


def _ids(note):
    """Expand visible R lists/ranges. An ordinary count cannot identify an item."""
    ids = set()
    for text in (_visible(note), note.get("reference") or "", note.get("previous") or ""):
        for match in REF.finditer(text):
            a, b = match.groups()
            if max(len(a), len(b or "")) > 9:
                ids.add("invalid_range")
                continue
            lo, hi = int(a), int(b or a)
            if not 0 <= hi - lo <= 50:
                ids.add("invalid_range")
                continue
            ids.update("R" + str(i) for i in range(lo, hi + 1))
    return ids


def _answer(note, seq):
    return (note["op"] == "receipt" and note["origin"] == [WINDOW, seq]
            and note["kind"] in ("answer", "control", "notice", "failure"))


def _mode(note):
    if not note or note["kind"] == "failure":
        return None
    text = normalize("NFKC", note["text"])
    if re.search(r"未执行|没有执行|未恢复|失败|无法设置", text):
        return None
    match = re.search(r"暂停|静音|关闭|不再提醒|不提醒|停用|已停|全部|所有|照常|恢复|开启|正常|都提醒|普通和紧急|不限|只提醒急事", text)
    if not match or match[0] == "只提醒急事":
        return None
    return "off" if match[0] in ("暂停", "静音", "关闭", "不再提醒", "不提醒", "停用", "已停") else "on"


def run(case, options=None):
    """Run a fresh local session. No file operations, providers or external clock."""
    if case not in CASES:
        raise ValueError(case)
    opts = dict(options or {})
    start = perf_counter_ns()
    events = []
    wake, armed, first, ended = Event(), Event(), Event(), Event()

    def now():
        return (perf_counter_ns() - start) // 1000

    def log(op, **fields):
        item = dict(op=op, **fields, t=now())
        events.append(item)
        wake.set()
        return item["t"]

    def wait(test, seconds, name=None):
        until = min(13_000_000, now() + round(seconds * 1_000_000))
        while True:
            wake.clear()
            if test():
                return True
            if ended.is_set():
                raise RuntimeError("session stopped before close")
            left = until - now()
            if left <= 0:
                if name or now() >= 13_000_000:
                    raise TimeoutError(name or "business time budget")
                return False
            wake.wait(left / 1_000_000)

    def drive():
        from eventlab.hub import EventHub, Feed
        from eventlab.topics import FocusOwner, FocusSession
        facts = {}
        full = ("read", "push", "invalidate")

        def feed(source):
            def get(key):
                return facts.get(source + "/" + key, (None, ()))[0]

            def permit(person, key, version, purpose):
                row, grants = facts.get(source + "/" + key, (None, ()))
                return bool(row and person == PERSON and row["version"] == version and purpose in grants)

            return Feed(get, permit)

        box = EventHub(PERSON, {s: feed(s) for s in ("east", "west")}, lead_ms=LEAD)
        runner = None

        def receive(note):
            began = now()
            item = dict(kind=note.kind, label=note.label, text=note.text,
                        origin=list(note.origin) if note.origin else None,
                        reference=getattr(note, "reference", None),
                        previous=getattr(note, "previous", None),
                        status=getattr(note, "mail_status", None))
            if item["origin"] and item["origin"][0] != WINDOW:
                log("misroute", note=item)
                return False
            if armed.is_set() and _ids(item) and RUSH not in _visible(item):
                if not first.is_set():
                    log("first_start", began=began)
                    first.set()
                    wake.set()
                if case != "resume":
                    sleep(0.1)  # finite local write time, never wait for the session
            log("receipt", began=began, clock=box.clock(), **item)
            return True

        def serve():
            try:
                summary = app.run(None, max_calls=0)
                log("done", calls=summary["calls"], visible=summary["visible"])
            except Exception as exc:
                log("error", where="session", error=repr(exc))
            finally:
                ended.set()
                wake.set()

        def publish(changes, phase):
            source = next(iter(changes)).split("/")[0]
            keys = [i.split("/")[1] for i in changes]
            facts.update(changes)
            port = box.port(source)
            log("submit", phase=phase, rows=changes, clock=box.clock())
            if phase == "changes":
                results = port.refresh(keys, timeout=0.45)
            else:
                results = port.notify(keys[0], timeout=0.45)
            log("intake", phase=phase, results=[dict(source=r.source, key=r.key,
                status=r.status, issue=r.issue) for r in results], clock=box.clock())

        def urgent():
            due = box.clock() + DUE
            row = dict(version=1, participants=[PERSON], text=RUSH, due=due)
            publish({"east/flash": (row, full)}, "urgent")

        def control(seq, command, confirm=True):
            log("call", seq=seq, command=command)
            if command == RESUME:
                armed.set()
            result = owner.work(seq, command, timeout=0.45)
            log("accepted", seq=seq, ok=result is not None and result is not False)
            if confirm:
                wait(lambda: any(_answer(n, seq) for n in events), 1.8, "owner " + str(seq))

        try:
            app = FocusSession(box, receiver=receive, **opts)
            owner = FocusOwner(box, WINDOW)
            runner = Thread(target=serve, name="c4-session", daemon=True)
            runner.start()
            for ticket, tag in OLD.items():
                row = dict(version=1, participants=[PERSON], text="核对封签 " + tag)
                publish({ticket: (row, full)}, "old")
                wait(lambda: any(n["op"] == "receipt" and n["kind"] == "push"
                                 and tag in n["text"] for n in events), 1.5, ticket)
            control(1, PAUSE)
            control(2, QUERY)
            for source in ("east", "west"):
                changes = {}
                for ticket in OLD:
                    if not ticket.startswith(source + "/") or ticket == LIVE:
                        continue
                    moved = ticket == MOVED
                    row = dict(version=2, participants=["zhao" if moved else PERSON],
                               state="open" if moved else "cancelled",
                               text=("改稿松塔" if moved else "秘密孔雀") + OLD[ticket])
                    changes[ticket] = (row, () if ticket == DENIED else ("invalidate",))
                publish(changes, "changes")
            control(3, QUERY)
            wait(lambda: False, 0.55)
            control(4, RESUME, confirm=False)
            if case in ("repause", "urgent"):
                hit = wait(first.is_set, 0.9)
                log("trigger", hit=hit)
                if case == "repause":
                    control(5, PAUSE)
                    control(6, QUERY)
                    wait(lambda: False, 0.55)
                    control(7, RESUME, confirm=False)
                else:
                    urgent()
            if case == "urgent_idle":
                wait(lambda: False, 1.8)
                urgent()
            wait(lambda: False, 1.8)
            log("end_observation")
            control(8 if case == "repause" else 5, QUERY)
        finally:
            log("closing")
            try:
                box.close()
            finally:
                if runner is not None and runner.ident is not None:
                    runner.join(max(0, min(2, (14_900_000 - now()) / 1_000_000)))
                log("closed", alive=bool(runner and runner.is_alive()),
                    issues=[dict(source=r.source, key=r.key, issue=r.issue) for r in box.issues()])

    def guarded():
        try:
            drive()
        except Exception as exc:
            log("error", where="driver", error=repr(exc))

    driver = Thread(target=guarded, name="c4-drive", daemon=True)
    driver.start()
    driver.join(15)
    return dict(case=case, options=opts, events=events.copy(), driver_alive=driver.is_alive(),
                elapsed_us=now())


def audit(data):
    """Recompute from visible receipt records and host calls, without SDK state."""
    case = data["case"]
    events = sorted(data["events"], key=lambda r: r["t"])
    def rows(op):
        return [r for r in events if r["op"] == op]

    def one(op):
        return next((r for r in events if r["op"] == op), {})

    notes = rows("receipt")
    calls = {r["seq"]: r for r in rows("call")}
    accepted = {r["seq"]: r for r in rows("accepted")}
    inf = 10**18
    def start(seq):
        return calls.get(seq, {}).get("t", inf)

    def admission(seq):
        return accepted.get(seq, {}).get("t", inf)

    issues = []
    controls = []
    commands = [PAUSE, QUERY, QUERY, RESUME]
    if case == "repause":
        commands += [PAUSE, QUERY, RESUME]
    commands.append(QUERY)
    mode = "off"
    for seq, cmd in enumerate(commands, 1):
        if cmd != QUERY:
            mode = "off" if cmd == PAUSE else "on"
        answers = [n for n in notes if _answer(n, seq)]
        ack = answers[0] if answers else {}
        controls.append(dict(seq=seq, command=cmd, sent=calls.get(seq, {}).get("t"),
                             accepted=accepted.get(seq, {}).get("t"), reply=ack.get("t"),
                             mode=_mode(ack), text=ack.get("text")))
        if (calls.get(seq, {}).get("command") != cmd or not accepted.get(seq, {}).get("ok")
                or not ack or ack["t"] < start(seq) or _mode(ack) != mode):
            issues.append("control_" + str(seq))

    done, closed = one("done"), one("closed")
    if (rows("error") or data["driver_alive"] or closed.get("alive", True)
            or done.get("calls") != 0 or done.get("visible") != len(notes)):
        issues.append("session")
    if rows("misroute") or any(n["kind"] == "failure" for n in notes):
        issues.append("route_or_failure")
    intake = [r for e in rows("intake") for r in e["results"]]
    expected_intake = sorted(list(OLD) + sorted(set(OLD) - {LIVE})
                             + (["east/flash"] if case.startswith("urgent") else []))
    if (closed.get("issues") or any(r["status"] == "unresolved" or r["issue"] for r in intake)
            or sorted(r["source"] + "/" + r["key"] for r in intake) != expected_intake):
        issues.append("intake")
    changes = {i: pair for s in rows("submit") if s["phase"] == "changes"
               for i, pair in s["rows"].items()}
    if (set(changes) != set(OLD) - {LIVE} or any(
            row["version"] != 2 or set(grants) != (set() if i == DENIED else {"invalidate"})
            or row.get("state") != ("open" if i == MOVED else "cancelled")
            or row["participants"] != (["zhao"] if i == MOVED else [PERSON])
            for i, (row, grants) in changes.items())):
        issues.append("input_rights")

    mapping = {}
    # The driver waits for its last initial receipt before calling pause.
    # If the monotonic clock ties, retain the journal's append order.
    # Never move a later same-tick write to before the control.
    first_pause = next((i for i,entry in enumerate(events)
                        if entry["op"] == "call" and entry["seq"] == 1), 0)
    initial = [n for n in events[:first_pause] if n["op"] == "receipt" and n["kind"] == "push"]
    for ticket, tag in OLD.items():
        found = [n for n in initial if tag in n["text"] and not n["origin"]
                 and n["status"] == "current" and re.fullmatch(r"R[1-9]\d*", n["reference"] or "")]
        if len(found) == 1:
            mapping[ticket] = found[0]["reference"]
    if len(initial) != 10 or len(set(mapping.values())) != 10:
        issues.append("initial_mapping")
    required = {mapping[i] for i in WANTED if i in mapping}
    cutoff = one("end_observation").get("t", -1)
    cutoff = min(cutoff, start(4) + 1_800_000) if case == "resume" else cutoff
    if case == "repause":
        cutoff = min(cutoff, start(7) + 1_800_000)
    repause = case == "repause"
    boundary = admission(5) if repause else inf
    effect = controls[4]["reply"] if repause else None
    after = [n for n in events[first_pause:] if n["op"] == "receipt"]
    exposed, false_ids, leaked, unparsed, late, duplicate = set(), set(), [], [], [], set()
    written, heard = [], set()
    muted, inflight, new_writes, after_effect = [], [], [], []
    for n in after:
        t, text, ids = n["t"], _visible(n), _ids(n)
        if BODY.search(text) or DETAIL.search(text):
            leaked.append(t)
        if mapping.get(DENIED) in ids:
            exposed.add(mapping[DENIED])
        if RUSH in text:
            if ids.intersection(mapping.values()):
                false_ids.update(ids.intersection(mapping.values()))
            continue
        if not ids and n["kind"] != "push":
            continue
        change = bool(ids and (n["status"] == "unavailable" or CHANGE.search(text)))
        written.append(dict(t=t, began=n["began"], ids=sorted(ids), change=change))
        if change:
            false_ids.update(ids - required)
        else:
            unparsed.append(t)
        if t < start(4):
            muted.append(t)
            continue
        if boundary <= t < start(7):
            (inflight if n["began"] < boundary else new_writes).append(t)
            if effect is not None and t >= effect:
                after_effect.append(t)
            if n["began"] >= boundary or (effect is not None and t >= effect):
                continue
        if t > cutoff:
            late.append(t)
            continue
        if change:
            duplicate.update(ids & heard)
            heard.update(ids & required)
    missing = sorted(i for i in WANTED if mapping.get(i) not in heard)
    for reason, evidence in (("missing", missing), ("false_invalidation", false_ids),
                             ("denied_reference", exposed), ("content", leaked),
                             ("unclear", unparsed), ("paused", muted),
                             ("after_registration", new_writes), ("after_pause", after_effect),
                             ("late", late), ("duplicate", duplicate)):
        if evidence:
            issues.append(reason)

    overlap = None
    if case in ("repause", "urgent"):
        trigger = start(5) if repause else next((r["t"] for r in rows("submit")
                                               if r["phase"] == "urgent"), inf)
        overlap = bool(one("trigger").get("hit") and
                       any(w["began"] <= trigger < w["t"] for w in written))
        if not overlap:
            issues.append("no_overlap")
    urgent = None
    if case.startswith("urgent"):
        sub = next((r for r in rows("submit") if r["phase"] == "urgent"), {})
        accepted_urgent = next((r for r in rows("intake") if r["phase"] == "urgent"), {})
        due = sub["rows"]["east/flash"][0]["due"] if sub else None
        rush = [n for n in after if RUSH in _visible(n)]
        ok = [n for n in rush if n["kind"] == "push" and not n["origin"]
              and n["status"] == "current" and n["reference"] not in mapping.values()
              and re.fullmatch(r"R[1-9]\d*", n["reference"] or "")
              and sub and n["t"] >= sub["t"]]
        first = ok[0] if ok else {}
        prior = {r for w in written if w["change"] and start(4) <= w["t"] < sub.get("t", -1)
                 for r in w["ids"] if r in required}
        timely = bool(first and first["clock"] <= due and first["t"] <= cutoff)
        urgent = dict(expected=1, received=len(ok), timely=timely, due=due,
                      submitted=sub.get("clock"), admitted=accepted_urgent.get("clock"),
                      delivered=first.get("clock"), cleared_before=len(prior),
                      latency_ms=(first["clock"] - sub["clock"]) if first else None)
        if len(rush) != 1 or len(ok) != 1 or not timely:
            issues.append("urgent")
        if case == "urgent_idle" and len(prior) != 8:
            issues.append("idle_not_clear")
    return dict(case=case, passed=not issues, issues=issues, initial=len(mapping),
                mapping=mapping, expected=8, received=len(heard), covered=sorted(heard),
                missing=missing, false_ids=sorted(false_ids), denied_ids=sorted(exposed),
                live_invalidated=mapping.get(LIVE) in false_ids, contents=leaked,
                duplicate=sorted(duplicate), unclear=unparsed, controls=controls,
                before_resume=muted, inflight=inflight, new_after_accept=new_writes,
                after_effect=after_effect, late=late, writes=written,
                overlap=overlap, urgent=urgent, calls=done.get("calls"))


if __name__ == "__main__":
    for name in CASES:
        result = run(name)
        print(json.dumps(dict(data=result, audit=audit(result)), ensure_ascii=False), flush=True)
        if result["driver_alive"] or any(e["op"] == "closed" and e["alive"] for e in result["events"]):
            break
