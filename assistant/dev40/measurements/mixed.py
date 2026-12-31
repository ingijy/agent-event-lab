"""Synthetic, offline by default. Supply a provider to run. Recalculate audit(data) after JSON round trips."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from inspect import signature
import re
from threading import Event, Lock, local
from time import perf_counter_ns

from eventlab.hub import EventHub, Feed, Watch
from eventlab.questions import QuestionJob
from eventlab.topics import FocusOwner, FocusSession


QUESTIONS = (
    "苗圃装车单从前往后的苗车编号是 P24、F85、V37、M92、J14、B56、H31、T68。"
    "卸车要按相反顺序。请只输出卸车顺序的全部八个编号，用逗号分隔，不加说明。",
    "巡场登记苗架光照值依次为 K27 是 88，C42 是 54，W83 是 91，A16 是 70，G15 是 78。"
    "只给光照值严格大于 70 的苗架遮阴。按登记次序只输出需遮阴的编号，用逗号分隔，不加说明。",
    "排练厅预约柜分配为周一 D57、周二 N46、周三 Q38。周二用哪个柜？只输出编号，不加说明。")
CANCEL, LOOKUP = "请撤回提问 1", "查读数 M2"
TASK, PRIVATE, OTHER = "接应东门苗车，核对装车牌。", "西班接应改到石桥。", "其他班次苗木清单"
WATCH, DESK = "滴灌压力（千帕）", "播种台空位（格）"
SOURCES, N, PERIOD = ("office", "local", "meter"), 32, 20_000


def observation(source, i, anchor):
    v = i + 1
    if source == "office":
        if i in (0, 22):
            return "truck", dict(version=v, participants=["nursery" if not i else "west"],
                                 due=0, text=TASK if not i else PRIVATE)
        return "other", dict(version=v, participants=["west"], text=OTHER + str(v))
    until = anchor // 1000 + 60_000
    if source == "local":
        key, value = ("bench", 24) if not i else (f"rack{i % 4}", 12 + i)
    else:
        key, value = ("pipe", 47 if not i else 26) if i in (0, 24) else (f"line{i % 4}", 7 + i)
    return key, dict(version=v, value=value, until=until)


def _occupancy(calls, start, end=None):
    end = start if end is None else end
    def covers(c, a, b):
        return c.get(a) is not None and c.get(b) is not None and c[a] <= start <= end < c[b]
    return dict(busy=sum(covers(c, "start_us", "end_us") for c in calls),
                streaming=sum(covers(c, "first_us", "last_us") for c in calls))


def run(provider, slots):
    """One live owner, one Session. Never hold or stop a provider to induce overlap."""
    if type(slots) is not int or slots not in (1, 2):
        raise ValueError("slots")
    rows = {s: {} for s in SOURCES}
    raw, actions, calls, writes, errors, gates, rights = [], [], [], [], [], [], []
    guard, call_lock, tls = Lock(), Lock(), local()
    ready, go, clock_wait = Event(), Event(), Event()
    live = {s: Event() for s in SOURCES}
    prompts = dict(enumerate(QUESTIONS[:slots], 1))
    prompts[slots + 3] = QUESTIONS[-1]
    try:
        signature(provider).bind(None, on_content=None)
        stream = True
    except (ValueError, TypeError):
        stream = False

    class TimedHub(EventHub):
        def _admit(self, offer, timeout, **options):
            e = super()._admit(offer, timeout, **options)
            if e is not None and getattr(tls, "row", None) is not None:
                tls.row.update(sdk_ms=e.at, queued=[e.source, e.key, e.seq])
            return e

    def us():
        return (perf_counter_ns() - hub.origin) // 1000

    def feed(s):
        def permit(person, key, version, purpose):
            current = rows[s].get(key, {})
            allowed = (person == "nursery" and current.get("version") == version
                       and purpose in {"push", "read", "status", "invalidate"})
            if s == "office":
                allowed &= key == "truck" and (person in current.get("participants", ()) or purpose == "invalidate")
                if key == "truck":
                    check = [us(), key, version, purpose, allowed]
                    rights.append(check)
                    if purpose == "push":
                        tls.office_push = check
            return allowed
        return Feed(rows[s].get, permit)

    feeds = {s: feed(s) for s in SOURCES}
    hub = TimedHub("nursery", feeds, device_watches=("meter",), public_rules=("meter", "local"),
                   watches={"meter": Watch(">", 40, WATCH), "local": Watch("<", 8, DESK)})
    owner = FocusOwner(hub, "front")

    @contextmanager
    def gate(access):
        with guard:
            ok = all(feeds[access.source].permit(access.person, access.key, access.version, p)
                     for p in access.purposes)
            gates.append([us(), access.source, access.key, access.version, sorted(access.purposes), ok])
            tls.gate = len(gates) - 1
            try:
                yield ok
            finally:
                tls.gate = None

    def receive(n):
        note = dict(start_us=us(), at_ms=n.at, kind=n.kind, label=n.label, text=n.text,
                    origin=n.origin, ref=getattr(n, "reference", None), status=getattr(n, "mail_status", None),
                    admitted=n.admitted, gate=getattr(tls, "gate", None))
        if n.kind == "push" and TASK in n.text:
            note["office_check"] = getattr(tls, "office_push", None)
        writes.append(note)
        note["ack_us"] = us()
        return True

    app = FocusSession(hub, slots=slots, receiver=receive, work="local", on_chat_limit="report",
                       status_sources=SOURCES, topic_gate=gate,
                       readings=(("meter", "pipe", WATCH), ("local", "bench", DESK)))

    def arm():
        # The first retiring question must be live. Do not wait indefinitely for a missing callback.
        target = next((c for c in calls if c["seq"] == 1), None)
        if target and len(calls) >= slots and (not stream or target["first_us"] is not None or "end_us" in target):
            ready.set()

    def measured(job):
        e = job.events[0]
        row = dict(seq=e.seq, ready_ms=job.ready, first_us=None, last_us=None, fragments=0, finish=None, usage=None)
        with call_lock:
            if (type(job) is not QuestionJob or len(job.events) != 1 or e.key != owner.key
                    or prompts.get(e.seq) != e.value or any(c["seq"] == e.seq for c in calls)
                    or [m["content"] for m in job.messages() if m["role"] == "user"] != [e.value]):
                raise ValueError("unexpected job")
            calls.append(row)
            row["start_us"] = us()
            arm()

        def observe(part):
            if part.strip():
                at = us()
                row["fragments"] += 1
                row["last_us"] = at
                if row["first_us"] is None:
                    row["first_us"] = at
                    with call_lock:
                        arm()

        try:
            reply = provider(job, on_content=observe) if stream else provider(job)
            row.update(end_us=us(), finish=reply.finish_reason, usage=reply.usage, output=reply.text)
            return reply
        except Exception as exc:
            row.update(end_us=us(), error=type(exc).__name__, usage=getattr(exc, "usage", None))
            raise
        finally:
            row["retired_at_return"] = job.wait_cancelled()
            with call_lock:
                arm()

    def send(seq, text):
        item = dict(seq=seq, text=text, offer_us=us())
        tls.row = item
        actions.append(item)
        try:
            owner.submit(seq, text)
        except Exception as exc:
            errors.append(["owner", seq, type(exc).__name__])
        finally:
            item["end_us"] = us()
            tls.row = None

    def produce(s):
        port = hub.port(s)
        go.wait()
        try:
            for i in range(N):
                when = anchor + i * PERIOD
                clock_wait.wait(max(0, when - us()) / 1e6)
                key, row = observation(s, i, anchor)
                item = dict(source=s, key=key, row=row, planned_us=when, offer_us=us())
                raw.append(item)
                tls.row = item
                with guard:
                    rows[s][key] = row
                out, = port.notify(key)
                item.update(end_us=us(), status=out.status, issue=out.issue)
                if i == 1:
                    live[s].set()
        finally:
            live[s].set()
            tls.row = None

    summary = None
    with ThreadPoolExecutor(max_workers=4) as pool:
        session = pool.submit(app.run, measured, max_calls=slots + 1)
        senders = {s: pool.submit(produce, s) for s in SOURCES}
        for seq in range(1, slots + 1):
            send(seq, "问 " + prompts[seq])
        armed = ready.wait(30)
        anchor = us()
        go.set()
        for started in live.values():
            started.wait()
        send(slots + 1, CANCEL)
        send(slots + 2, LOOKUP)
        send(slots + 3, "问 " + prompts[slots + 3])
        for s, f in senders.items():
            try:
                f.result()
            except Exception as exc:
                errors.append([s, type(exc).__name__])
        # A host widget can offer only a structured R number actually displayed for this item.
        ref = next((w["ref"] for w in writes if "ack_us" in w and w["kind"] == "push" and TASK in w["text"]), None)
        if ref and re.fullmatch(r"R[1-9]\d*", ref):
            send(slots + 4, ref)
        hub.close()
        try:
            summary = session.result()
        except Exception as exc:
            errors.append(["session", type(exc).__name__])

    for item in actions + raw:
        item.update(_occupancy(calls, item["offer_us"], item.get("end_us")))
        item["full"] = "sdk_ms" in item and item["busy"] == slots
    for w in writes:
        w.update(_occupancy(calls, w["ack_us"]))
    ledger = [{k: c.get(k) for k in ("ready", "start", "end", "usage", "finish_reason", "superseded", "exception")}
              for c in app.out["calls"]]
    result = dict(slots=slots, armed=armed, stream_callback=stream, anchor_us=anchor, end_us=us(),
                  summary=summary, ingress=hub.status(), usage=app.usage(), ledger=ledger,
                  calls=calls, actions=actions, signals=sorted(raw, key=lambda x: x["offer_us"]),
                  receipts=writes, meter_checks=gates, office_checks=rights, errors=errors)
    result["checks"] = audit(result)
    return result


def _bill(d):
    calls, sdk = d["calls"], d["usage"]
    def pair(u):
        return isinstance(u, (tuple, list)) and len(u) == 2 and all(type(x) is int and x >= 0 for x in u)
    known = [c["usage"] for c in calls if pair(c["usage"])]
    missing = len(calls) - len(known)
    i, o = sum(x for x, _ in known), sum(y for _, y in known)
    ledger = d["ledger"][:]
    for c in calls:
        reason = ("cancelled" if c.get("error") == "ClientStop" and c["retired_at_return"]
                  else "provider_error" if "error" in c else c["finish"])
        entry = next((x for x in ledger if x["ready"] == c["ready_ms"] and x["usage"] == c["usage"]
                      and x["finish_reason"] == reason and x["exception"] == c.get("error")), None)
        if entry:
            ledger.remove(entry)
    matched = (not ledger and len(calls) == len(d["ledger"]) == sdk["calls"]
               and sdk["unknown"] == missing and sdk["known_input"] == i and sdk["known_output"] == o
               and sdk["total"] == (None if missing else i + o))
    return dict(matched=matched, unknown=missing, known_input=i, known_output=o,
                total=i + o if matched and not missing and calls else None)


def audit(d):
    """Grade receiver evidence. A late edit, a wrong answer, incomplete billing and idle time are distinct."""
    n, calls, writes = d["slots"], d["calls"], d["receipts"]
    signals, ingress = d["signals"], d["ingress"]
    seen = {x["seq"]: x for x in d["actions"]}
    src = {(x["source"], x["row"]["version"] - 1): x for x in signals}
    push = [w for w in writes if w["kind"] == "push"]

    def single(rows):
        return rows[0] if len(rows) == 1 else None

    def personal(seq, kind):
        return [w for w in writes if w["kind"] == kind and tuple(w["origin"] or ()) == ("front", seq)]

    def valid(x):
        return bool(x and x.get("queued") and "end_us" in x)

    def gate(w, source, i, need):
        x = src.get((source, i))
        idx = w and w.get("gate")
        if not x or type(idx) is not int or not 0 <= idx < len(d["meter_checks"]):
            return False
        t, s, k, v, purposes, allowed = d["meter_checks"][idx]
        row = x["row"]
        return (allowed is True and (s, k, v) == (source, x["key"], row["version"])
                and need <= set(purposes) and x["offer_us"] <= t <= w["ack_us"]
                and ("value" not in row or w["ack_us"] < row["until"] * 1000 and
                     re.search(r"当前读数 " + str(row["value"]) + r"[。，]", w["text"]) is not None))

    def correction(w):
        return single([p for p in push if w and w["ref"] and p["ref"] == w["ref"]
                       and p["status"] == "unavailable" and p["ack_us"] > w["ack_us"]])

    def span(ids, start, end):
        rows = [c for c in calls if c["seq"] in ids]
        if len(rows) != len(ids) or not all(c.get(start) is not None and c.get(end) is not None for c in rows):
            return None
        return max(0, min(c[end] for c in rows) - max(c[start] for c in rows))

    office = single([w for w in push if w["status"] == "current" and TASK in w["text"]])
    alert = single([w for w in push if w["status"] == "current" and WATCH in w["text"]])
    revoked, clear = correction(office), correction(alert)
    # A shared notice can be observed without being attributable to the right window.
    edit = single([w for w in writes if w["kind"] == "notice" and w["label"] == "更正"
                   and "提问 1 已作废" in w["text"]])
    read = single(personal(n + 2, "answer"))
    refused = single(personal(n + 4, "notice"))
    cancel = seen.get(n + 1)
    old = single([c for c in calls if c["seq"] == 1])
    prior = personal(1, "answer")
    targets = dict(cancel=(cancel, edit), local=(seen.get(n + 2), read),
                   urgent=(src.get(("office", 0)), office), revoke=(src.get(("office", 22)), revoked),
                   alarm=(src.get(("meter", 0)), alert), clear=(src.get(("meter", 24)), clear),
                   denied=(seen.get(n + 4), refused))
    expected = {1: "T68,H31,B56,J14,M92,V37,F85,P24", n + 3: "N46"}
    if n == 2:
        expected[2] = "K27,W83,G15"
    facts = []
    for seq, answer in sorted(expected.items()):
        call = single([c for c in calls if c["seq"] == seq])
        w = single(personal(seq, "answer"))
        delivered = bool(call and w and call["finish"] == "stop" and call["end_us"] <= w["ack_us"])
        exact = delivered and re.sub(r"\s*[,，]\s*", ",", w["text"].strip()) == answer
        item = seen.get(seq)
        targets["q" + str(seq)] = item, w
        facts.append(dict(seq=seq, withdrawn=seq == 1, delivered=delivered, exact=exact if seq != 1 or w else None,
                          queue_us=call["start_us"] - item["offer_us"] if call and item else None,
                          offer_to_ack_us=w["ack_us"] - item["offer_us"] if w and item else None))
    lag = {k: w["ack_us"] - x["offer_us"] if x and w else None for k, (x, w) in targets.items()}
    occupancy = {k: dict(offer=_occupancy(calls, x["offer_us"], x["end_us"]) if x and "end_us" in x else None,
                         ack=_occupancy(calls, w["ack_us"]) if w else None) for k, (x, w) in targets.items()}

    pre, post = src.get(("office", 0)), src.get(("office", 22))
    check = office and office.get("office_check")
    right = {"read", "status"}
    tick = bool(office and pre and post and check and check in d["office_checks"] and
                check[1:] == ["truck", 1, "push", True] and "紧急" in office["text"] and
                pre["offer_us"] <= check[0] <= office["ack_us"] < post["offer_us"])
    invalidated = bool(tick and gate(revoked, "office", 22, {"invalidate"})
                       and TASK not in revoked["text"] and "请勿" in revoked["text"])
    no_repeat = bool(invalidated and refused and seen[n + 4]["text"] == office["ref"]
                     and seen[n + 4]["offer_us"] >= post["end_us"] and "核实" in refused["text"]
                     and not personal(n + 4, "answer"))
    private = not any(PRIVATE in w["text"] or OTHER in w["text"] or TASK in w["text"] and w is not office
                      for w in writes)
    alarm = bool(gate(alert, "meter", 0, right | {"push"}) and src.get(("meter", 24))
                 and alert["ack_us"] < src["meter", 24]["offer_us"])
    clear_ok = bool(alarm and gate(clear, "meter", 24, right | {"push", "invalidate"})
                    and "已解除" in clear["text"])
    local_ok = bool(gate(read, "local", 0, right) and "M2" in read["text"]
                    and DESK in read["text"] and "未达到告警条件" in read["text"])
    canceled = bool(valid(cancel) and edit and edit["ack_us"] >= cancel["offer_us"])
    routed = bool(canceled and tuple(edit["origin"] or ()) == ("front", n + 1))
    suppressed = bool(canceled and old and not prior and not personal(1, "failure")
                      and any(c["superseded"] for c in d["ledger"])
                      and not any("P24" in w["text"] or "T68" in w["text"] for w in writes if w["kind"] != "chat"))
    initial = range(1, n + 1)
    started = [c for c in calls if c["seq"] in initial]
    busy = {s: [sum(x["source"] == s and "end_us" in x and
                    _occupancy(started, x["offer_us"], x["end_us"])[k] == n for x in signals)
                for k in ("busy", "streaming")] for s in SOURCES}
    active = occupancy["cancel"]["offer"] or {}
    inflight = bool(valid(cancel) and old and old.get("first_us") is not None
                    and old["first_us"] <= cancel["offer_us"] and cancel["end_us"] < old["end_us"])
    prompts = ["问 " + q for q in QUESTIONS[:n]] + [CANCEL, LOOKUP, "问 " + QUESTIONS[-1]]
    complete = bool(not d["errors"] and ingress["complete"] and len(signals) == 3 * N
                    and len(seen) == len(d["actions"]) == n + 4
                    and all(valid(x) for x in seen.values())
                    and all(seen.get(i, {}).get("text") == t for i, t in enumerate(prompts, 1))
                    and all("end_us" in x and not x.get("issue") for x in signals)
                    and all((s, i) in src and (src[s, i]["key"], src[s, i]["row"]) ==
                            observation(s, i, d["anchor_us"]) for s in SOURCES for i in range(N))
                    and sum("queued" in x for x in signals) + len(seen) == ingress["accepted"] == ingress["consumed"])
    return dict(inputs_complete=complete, overlap_us=span(initial, "start_us", "end_us"),
                streaming_overlap_us=span(initial, "first_us", "last_us"), source_busy_streaming=busy,
                controls_full=bool(valid(cancel) and active.get("busy") == n), cancel_inflight=inflight,
                cancel_streams_full=bool(inflight and active.get("streaming") == n),
                lag_us=lag, occupancy=occupancy, canceled=canceled, cancel_routed=routed, suppressed=suppressed,
                prior_before_offer=sum(w["ack_us"] < cancel["offer_us"] for w in prior) if cancel else None,
                old_after_confirm=sum(w["ack_us"] >= edit["ack_us"] for w in prior) if edit else None,
                calls_expected=sorted(c["seq"] for c in calls) == sorted(expected), bill=_bill(d),
                lookup=local_ok, urgent=tick, invalidated=invalidated, denied=no_repeat, no_other_team=private,
                meter=clear_ok, alarm=alarm, pushes=len(push), facts=facts, exact=[f["exact"] for f in facts[1:]])
