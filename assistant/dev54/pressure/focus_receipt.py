"""Synthetic FocusSession receipt probe. No model, service, file or install access.

Use python -I -B -X utf8 focus_receipt.py sync in the baseline environment,
then use written in the candidate environment. Imported callers can use run(mode).
The gate checks causal progress, not relative speed. No fixed sleeps.
"""
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
import json
import sys
from threading import Condition, Event
from time import perf_counter_ns

from eventlab import session
from eventlab.hub import EventHub, Feed
from eventlab.topics import FocusOwner, FocusSession


PERSON = "operator"
KEY = "transfer"  # Deliberately identical across independent sources.
TEXT = {
    "main1": "请立刻到西台签收蓝色样册。",
    "main2": "交接已改到南台，请立刻签收红色校样。",
    "north": "请立刻放行北侧的校对车辆。",
    "south": "请立刻给南侧取件员开门。",
}
PRIVATE = "撤权后不得展示的紫色凭证"
CASES = ("query_first", "replace", "withdraw", "withdraw_all")


def trial(mode, case):
    """Hold the first external acknowledgement only after the exact local write."""
    if case not in CASES or mode not in ("sync", "written"):
        raise ValueError((mode, case))
    written = mode == "written"
    if written and not hasattr(session, "Written"):
        raise RuntimeError("This SDK has no Written receipt. Use sync for the baseline.")

    # In both arms the first input has already been written when later offers start.
    first = "query" if case == "query_first" else "main1"
    following = ["main1" if first == "query" else "query", "north"]
    if case != "query_first":
        following.append("main2")
    following.append("south")
    expected = ["echo", "query", "main1", "north", "south"]
    start = 1 if first == "query" else 0
    if case == "replace":
        expected.append("main2")
    if case == "withdraw":
        expected.append("invalidate")

    condition = Condition()
    first_visible, release = Event(), Event()
    future = Future()
    rows, writes, events, grants, admissions = {}, [], [], [], []
    started = perf_counter_ns()

    def mark(action, route):
        # The producer and the receiver share this order even on a coarse clock.
        with condition:
            events.append(dict(action=action, route=route, ns=perf_counter_ns() - started))
            return len(events)

    def bind(name):
        def get(key):
            with condition:
                return rows.get(name) if key == KEY else None

        def permit(person, key, version, purpose):
            with condition:
                current = rows.get(name)
                ok = (person == PERSON and key == KEY and current is not None
                      and current["version"] == version
                      and purpose in ("read", "push", "invalidate"))
                if name == "main" and version == 2 and case.startswith("withdraw"):
                    ok = ok and purpose == "invalidate" and case == "withdraw"
                grants.append((name, version, purpose, ok))
                return ok
        return Feed(get, permit)

    hub = EventHub(PERSON, {name: bind(name) for name in ("main", "north", "south")},
                   lead_ms=1000)
    owner = FocusOwner(hub, "counter")

    def offer(route):
        begin = mark("offer", route)
        if route == "query":
            owner.post(1, "/查")
            status = "submitted"
        else:
            name = "main" if route.startswith("main") else route
            rev = 2 if route == "main2" else 1
            hidden = rev == 2 and case.startswith("withdraw")
            # Keep the same person, key, urgency and open state. Change the
            # version and its permissions. An intake result is not a write.
            with condition:
                rows[name] = dict(version=rev, participants=[PERSON], due=1,
                                  text=PRIVATE if hidden else TEXT[route])
            result, = hub.port(name).notify(KEY)
            status = result.status
        end = mark("submitted", route)
        admissions.append(dict(route=route, start=begin, end=end, status=status))

    def receive(note):
        state = getattr(note, "mail_status", None)
        ref = getattr(note, "reference", None)
        route = "unexpected"
        if (note.kind == "answer" and note.origin == ("counter", 1)
                and "提醒类别已开启" in note.text):
            route = "query"
        elif (note.kind == "chat" and note.origin == ("counter", 1)
              and note.text == "对话 · 现在的提醒设置是什么？"):
            route = "echo"
        elif note.kind == "push" and ref:
            if state == "unavailable":
                route = "invalidate"
            elif state == "current":
                hits = [label for label, text in TEXT.items() if text in note.text]
                if len(hits) == 1:
                    route, = hits
        # Sample only on the SDK owner thread, before this callback returns.
        prior = app.confirmation_status() if written else None
        item = dict(route=route, kind=note.kind, text=note.text, reference=ref,
                    previous=getattr(note, "previous", None), status=state,
                    origin=note.origin, admitted=note.admitted, prior=prior)
        with condition:
            initial = route == first and not first_visible.is_set()
            writes.append(item)  # The local private terminal actually writes here.
            item["write"] = mark("write", route)
            if initial:
                first_visible.set()
            condition.notify_all()
        if initial:
            if written:
                return session.Written(future)
            # The sync transport waits only on the independent producer's signal.
            # No call to the session, I/O, or wait for a later receipt here.
            if not release.wait(12):
                raise TimeoutError("producer did not release the synchronous receiver")
        item["return_true"] = mark("return_true", route)
        return True

    options = dict(confirmation_timeout_ms=15000) if written else {}
    app = FocusSession(hub, receiver=receive, urgent_on_ready=True, window=400, **options)
    progress = True
    with ThreadPoolExecutor(max_workers=1) as pool:
        consumer = pool.submit(app.run, None, max_calls=0)
        try:
            offer(first)
            if not first_visible.wait(4):
                if consumer.done():
                    consumer.result()
                raise TimeoutError("first local write not observed")
            for action in following:
                offer(action)
            if written:
                # A distinct Future must allow later local writes. Keep its result
                # pending until they arrive. A blocked candidate fails this check.
                with condition:
                    progress = condition.wait_for(
                        lambda: len(writes) >= len(expected) or consumer.done(), timeout=5)
            # Sync: the only receiver is still in its first callback. All offers
            # have returned. Do not wait for an impossible second callback.
        finally:
            with condition:
                barrier = mark("release_first_confirmation", first)
                if written:
                    future.set_result(True)
                else:
                    release.set()
            hub.close()
        summary = consumer.result(timeout=16)

    final = app.confirmation_status() if written else None
    ingress = hub.status()
    observed = [w["route"] for w in writes]
    before = [w["route"] for w in writes if w["write"] < barrier]
    current = [w for w in writes if w["status"] == "current"]
    refs = [w["reference"] for w in current]
    old = next((w["reference"] for w in current if w["route"] == "main1"), None)
    corrections = [w for w in writes if w["route"] == "invalidate"]
    denied = {(purpose, allowed) for name, rev, purpose, allowed in grants
              if name == "main" and rev == 2}
    revocation = case.startswith("withdraw")
    want = Counter(expected)
    checks = dict(
        all_offers_after_first=observed[start:start+1] == [first] and observed.index("echo") < observed.index("query") and all(
            writes[start]["write"] < a["start"] <= a["end"] < barrier for a in admissions[1:]),
        intake=all(a["status"] == ("submitted" if a["route"] == "query" else
                   "inactive" if revocation and a["route"] == "main2" else "active")
                   for a in admissions),
        progress_while_held=progress and Counter(before) == (want if written else Counter(["echo", first] if start else [first])),
        exactly_once=Counter(observed) == want,
        source_order=[r for r in observed if r in ("main1", "main2", "invalidate")]
                     == [r for r in expected if r in ("main1", "main2", "invalidate")],
        urgent_originals=all(w["reference"] and "紧急" in w["text"] for w in current)
                         and len(refs) == len(set(refs)),
        prior_link=all(not w["previous"] or w["route"] == "main2" and w["previous"] == old
                       for w in current),
        no_private_text=all(PRIVATE not in w["text"] for w in writes),
        correction=len(corrections) == int(case == "withdraw") and all(
            w["reference"] == old and not any(t in w["text"] for t in TEXT.values())
            for w in corrections),
        revoked_grants=not revocation or
                       {("read", False), ("push", False), ("invalidate", case == "withdraw")} <= denied,
        confirmed_before_later_writes=not written or all(
            w["prior"] == dict(confirmed=i - int(i > start), pending=int(i > start), failed=0)
            for i, w in enumerate(writes)),
        confirmed_at_end=not written or final == dict(confirmed=len(expected), pending=0, failed=0),
        complete=ingress["complete"] and not ingress["rejected"]
                 and ingress["accepted"] == ingress["consumed"] == summary["received"] == len(admissions),
        totals=summary["visible"] == len(expected) == len(writes)
               and summary["answers"] == 1 and summary["alerts"] == len(expected) - 2
               and summary["calls"] == 0 and summary["conflicts"] == 0
               and summary["by_kind"] == {"chat": 1, "answer": 1, "push": len(expected) - 2},
    )
    return dict(case=case, mode=mode, ok=all(checks.values()), checks=checks,
                first=first, before_first_confirmation=before, subsequent_while_held=before[start+1:],
                terminal=writes, events=events, admissions=admissions,
                main_revision_2_permissions=sorted(denied), ingress=ingress,
                summary=summary, confirmations=final)


def run(mode="auto"):
    if mode == "auto":
        mode = "written" if hasattr(session, "Written") else "sync"
    rows = [trial(mode, case) for case in CASES]
    return dict(mode=mode, scope="synthetic-local-order-only", ok=all(row["ok"] for row in rows),
                runs=rows)


if __name__ == "__main__":
    result = run(sys.argv[1] if len(sys.argv) == 2 else "auto")
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    raise SystemExit(0 if result["ok"] else 1)
