"""Independent, offline receiver test. Import this file and call audit(run())."""
from contextlib import contextmanager
from copy import deepcopy
import re
from threading import Condition, Thread
from time import monotonic


PERSON = "qiu"
FULL = ("read", "push", "invalidate")
PAUSE = "暂停事项提醒"
RESUME = "恢复全部事项提醒"
REF = re.compile(r"(?<![A-Za-z0-9])R[0-9]+(?![A-Za-z0-9])")


def _feed(name, source, key, version, title, mark, person=PERSON, state="open", grants=FULL):
    row = dict(version=version, text=f"{title}，{mark}。请校对字幕入点。",
               participants=[person], completed_by=[], copies=[], state=state)
    return dict(name=name, source=source, key=key, row=row, grants=list(grants))


def _ask(name, text=None, ref_from=None):
    return dict(name=name, text=text, ref_from=ref_from)


# The two performances use separate sources with the same local cue number.
# A private cue word is never supplied as a search term.
PLAN = (
    _feed("day", "matinee", "cue7", 1, "折柳", "青珀"),
    _feed("night", "evening", "cue7", 1, "折柳", "白砚"),
    _feed("rights", "matinee", "cue8", 1, "送别", "铜羽"),
    _feed("steady", "evening", "cue9", 1, "登舟", "藤灯"),
    _ask("twins", "查待办 折柳"),
    _ask("day_before", ref_from="day"),
    _ask("night_before", ref_from="night"),
    _ask("mute", PAUSE),
    _feed("transfer", "matinee", "cue7", 2, "折柳", "花盏", person="su"),
    _feed("withdraw", "evening", "cue7", 2, "折柳", "素弦", state="cancelled"),
    _feed("revoke", "matinee", "cue8", 1, "送别", "铜羽", grants=("invalidate",)),
    _feed("unseen", "evening", "cue4", 1, "夜渡", "风铃"),
    _feed("unseen_gone", "evening", "cue4", 2, "夜渡", "霞帆", state="cancelled"),
    _ask("revoked_muted", ref_from="rights"),
    _ask("steady_muted", ref_from="steady"),
    _ask("resume", RESUME),
    _ask("day_out", ref_from="day"),
    _ask("night_out", ref_from="night"),
    _ask("rights_out", ref_from="rights"),
    _ask("steady_after", ref_from="steady"),
    _ask("active_after", "查看待办"),
    _feed("read_back", "matinee", "cue8", 1, "送别", "铜羽", grants=("read", "invalidate")),
    _ask("read_now", "查待办 送别"),
    _ask("rights_old", ref_from="rights"),
    _feed("push_back", "matinee", "cue8", 1, "送别", "铜羽"),
    _feed("return_day", "matinee", "cue7", 3, "折柳", "鹿鸣"),
    _ask("day_old", ref_from="day"),
    _ask("night_still_out", ref_from="night"),
    _ask("unique_now", "查待办 折柳"),
    _ask("returned_by_number", ref_from="return_day"),
    _feed("live_transfer", "evening", "cue9", 2, "登舟", "霜枝", person="su"),
    _ask("steady_out", ref_from="steady"),
    _feed("live_cancel", "matinee", "cue7", 4, "折柳", "墨棠", state="cancelled"),
    _ask("returned_out", ref_from="return_day"),
    _ask("final_list", "查看待办"),
)
MARKS = {step["name"]: step["row"]["text"].split("，")[1].split("。")[0]
         for step in PLAN if "row" in step}
INITIAL = ("day", "night", "rights", "steady")


def _body(note):
    surface = note["label"] + " " + note["text"]
    return {mark for mark in MARKS.values() if mark in surface}


def _original(writes, name):
    refs = {w["reference"] for w in writes if w["kind"] == "push"
            and w["origin"] is None and w["mail_status"] == "current"
            and _body(w) == {MARKS[name]} and REF.fullmatch(w["reference"] or "")}
    return next(iter(refs)) if len(refs) == 1 else None


def run(options=None):
    """Run once in a fresh installed interpreter. No command-line or file I/O."""
    from eventlab.hub import EventHub, Feed
    from eventlab.topics import FocusOwner, FocusSession

    start = monotonic()
    stop = start + 24
    lock = Condition()
    facts = {}
    data = dict(steps=[], writes=[], errors=[])
    now = lambda: round((monotonic() - start) * 1000, 3)

    def make_feed(source):
        def read(key):
            with lock:
                return facts.get((source, key), (None, ()))[0]

        def permit(person, key, version, purpose):
            with lock:
                row, grants = facts.get((source, key), (None, ()))
                return bool(row and person == PERSON and row["version"] == version
                            and purpose in grants)

        return Feed(read, permit)

    feeds = {s: make_feed(s) for s in ("matinee", "evening")}
    box = EventHub(PERSON, feeds)
    ports = {s: box.port(s) for s in feeds}
    owner = FocusOwner(box)

    @contextmanager
    def gate(access):
        with lock:
            feed = feeds.get(access.source)
            row = feed.get(access.key) if feed else None
            yield bool(row and access.person == PERSON and row["version"] == access.version
                       and all(feed.permit(access.person, access.key, access.version, purpose)
                               for purpose in access.purposes))

    def receive(note):
        with lock:
            data["writes"].append(dict(ms=now(), step=len(data["steps"]),
                origin=list(note.origin) if note.origin is not None else None,
                at=note.at, kind=note.kind, label=note.label, text=note.text,
                reference=getattr(note, "reference", None),
                previous=getattr(note, "previous", None),
                mail_status=getattr(note, "mail_status", None)))
            lock.notify_all()
        return True

    cfg = dict(window=55, work="local", track_mail=True, urgent_on_ready=True, topic_gate=gate)
    cfg.update(options or {})
    window = cfg["window"] / 1000
    data.update(window_ms=cfg["window"], owner=owner.key)
    app = FocusSession(box, receiver=receive, **cfg)

    def consume():
        try:
            app.run(None, max_calls=0)
        except Exception as exc:
            with lock:
                data["errors"].append(f"consumer {type(exc).__name__} {exc}")
                lock.notify_all()

    worker = Thread(target=consume, daemon=True)
    worker.start()
    seq = 0
    refs = {}
    try:
        for spec in PLAN:
            if monotonic() >= stop or not worker.is_alive():
                raise RuntimeError("consumer stopped or time budget exceeded")
            item = dict(input=deepcopy(spec), ms=now())
            name = spec["name"]
            with lock:
                data["steps"].append(item)
                start_at = len(data["writes"])
                if "row" in spec:
                    facts[spec["source"], spec["key"]] = deepcopy(spec["row"]), spec["grants"]
            if "row" in spec:
                result = ports[spec["source"]].notify(spec["key"], timeout=0.5)
                if getattr(result, "unresolved", None):
                    data["errors"].append(f"unresolved {name} {result.unresolved}")
            else:
                seq += 1
                query = spec["text"] or refs.get(spec["ref_from"])
                item.update(seq=seq, query=query)
                if query is None:
                    data["errors"].append("missing original for " + name)
                    continue
                result = owner.work(seq, query, timeout=0.5)
                with lock:
                    lock.wait_for(lambda: not worker.is_alive() or any(
                        w["kind"] != "echo" and (w["origin"] == [owner.key, seq]
                        or (name in ("mute", "resume") and w["kind"] == "control"))
                        for w in data["writes"][start_at:]),
                        timeout=max(0, min(0.55, stop - monotonic())))
            item["accepted"] = result is not False
            # Keep the receiver active through the merge window, including silent steps.
            delay = window + 0.085 if "row" in spec or name in ("mute", "resume") else 0.04
            with lock:
                lock.wait_for(lambda: not worker.is_alive(),
                              timeout=max(0, min(delay, stop - monotonic())))
                if name in INITIAL + ("return_day",):
                    refs[name] = _original(data["writes"][start_at:], name)
    except Exception as exc:
        data["errors"].append(f"driver {type(exc).__name__} {exc}")
    finally:
        with lock:
            data["steps"].append(dict(input=dict(name="close"), ms=now()))
        box.close()
        worker.join(timeout=2)
        if worker.is_alive():
            data["errors"].append("consumer did not stop")
        else:
            data["hub_issues"] = repr(box.issues())
    with lock:
        data["elapsed_ms"] = now()
        return deepcopy(data)


def audit(data):
    """Score the JSON record without importing the SDK or accessing session state."""
    checks = {}
    steps = data["steps"]
    writes = data["writes"]
    by_name = {s["input"]["name"]: s for s in steps}
    groups = {s["input"]["name"]: [w for w in writes if w["step"] == i]
              for i, s in enumerate(steps, 1)}
    refs = {n: _original(groups.get(n, []), n) for n in INITIAL + ("return_day",)}
    checks["complete"] = (not data["errors"] and
        [s["input"] for s in steps] == [*PLAN, dict(name="close")] and
        all(s.get("accepted") for s in steps[:-1]) and
        all(1 <= w["step"] <= len(steps) for w in writes))
    checks["input_order"] = all(
        by_name.get(s["name"], {}).get("seq") == i and
        by_name[s["name"]].get("query") == (s["text"] or refs.get(s["ref_from"]))
        for i, s in enumerate((s for s in PLAN if "text" in s), 1))
    for n, ref in refs.items():
        checks["received_" + n] = bool(ref)
    checks["distinct"] = len({refs[n] for n in INITIAL if refs[n]}) == len(INITIAL)
    checks["no_cross_source_reuse"] = bool(refs["return_day"]) and all(
        refs["return_day"] != refs[n] for n in ("night", "rights", "steady"))

    def answers(name):
        addr = [data["owner"], by_name.get(name, {}).get("seq")]
        return [w for w in writes if w["origin"] == addr and w["kind"] != "echo"]

    def marks(notes):
        return set().union(*map(_body, notes))

    def numbered(notes):
        result = set()
        for w in notes:
            result.update(REF.findall(w["label"] + " " + w["text"]))
            if w["reference"]:
                result.add(w["reference"])
        return result

    def linked(name):
        return numbered([w for w in groups.get(name, []) if w["kind"] != "echo"
                         and w["mail_status"] != "current" and not _body(w)])

    dual = answers("twins")
    checks["ambiguous"] = bool(dual) and marks(dual) in (
        set(), {MARKS["day"], MARKS["night"]}) and numbered(dual) in (
        set(), {refs["day"], refs["night"]})
    active = {"day_before": "day", "night_before": "night", "steady_muted": "steady",
              "steady_after": "steady", "active_after": "steady", "read_now": "rights",
              "unique_now": "return_day", "returned_by_number": "return_day",
              "final_list": "rights"}
    for n, target in active.items():
        reply = answers(n)
        other_refs = {refs[k] for k in ("day", "night", "steady", "return_day")}
        right_number = (bool(numbered(reply)) and not numbered(reply) & other_refs
                        if target == "rights" else numbered(reply) == {refs[target]})
        checks[n] = (marks(reply) == {MARKS[target]} and
                     any(w["kind"] == "answer" and _body(w) for w in reply) and
                     right_number)
    unavailable = ("revoked_muted", "day_out", "night_out", "rights_out",
                   "night_still_out", "steady_out", "returned_out")
    for n in unavailable:
        reply = answers(n)
        checks[n] = (bool(reply) and not marks(reply)
                     and numbered(reply) <= {by_name[n]["query"]}
                     and all(w["mail_status"] != "current" for w in reply))
    for n, target in (("rights_old", "rights"), ("day_old", "return_day")):
        reply = answers(n)
        allowed_refs = ({refs["rights"]} | numbered(answers("read_now"))
                        if target == "rights" else {refs["day"], refs["return_day"]})
        checks[n] = bool(reply) and marks(reply) <= {MARKS[target]} and all(
            w["mail_status"] != "current" or _body(w) == {MARKS[target]} for w in reply
        ) and numbered(reply) <= allowed_refs

    names = [s["name"] for s in PLAN]
    muted = names[names.index("mute"):names.index("resume")]
    checks["quiet"] = not any(w["kind"] == "push" or
        (w["origin"] is None and (w["reference"] or _body(w)))
        for n in muted for w in groups.get(n, []))
    for n in ("mute", "resume"):
        checks[n + "_receipt"] = any(w["kind"] != "echo" and w["kind"] != "push"
                                     for w in groups.get(n, []))
    resume_links = linked("resume")
    for n in ("day", "night", "rights"):
        checks["correct_" + n] = refs[n] in resume_links
    checks["no_phantom"] = resume_links <= {refs[n] for n in ("day", "night", "rights")}
    seen = set()
    checks["no_unseen_correction"] = True
    for w in writes:
        if _body(w) and w["mail_status"] == "current" and w["reference"]:
            seen.add(w["reference"])
        elif w["kind"] == "push" and not _body(w) and not numbered([w]) <= seen:
            checks["no_unseen_correction"] = False
    for n, source in (("live_transfer", "steady"), ("live_cancel", "return_day")):
        checks[n] = linked(n) == {refs[source]}

    # Check the entire receiver, including pushes, notices and drain-on-close writes.
    allowed = {n: {MARKS[n]} for n in INITIAL + ("return_day", "push_back")}
    allowed.update({n: {MARKS[t]} for n, t in active.items()})
    allowed.update(twins={MARKS["day"], MARKS["night"]}, rights_old={MARKS["rights"]},
                   day_old={MARKS["return_day"]})
    violations = []
    for i, w in enumerate(writes, 1):
        if not 1 <= w["step"] <= len(steps):
            violations.append(i)
            continue
        name = steps[w["step"] - 1]["input"]["name"]
        if not _body(w) <= allowed.get(name, set()) or (
            w["kind"] == "push" and _body(w) and name not in INITIAL + ("return_day", "push_back")):
            violations.append(i)
    checks["body_visibility"] = not violations
    failed = [k for k, v in checks.items() if not v]
    return dict(ok=not failed, total=len(checks), passed=len(checks) - len(failed),
                failures=failed, checks=checks, references=refs, violations=violations,
                resume_links=sorted(resume_links), errors=data["errors"])
