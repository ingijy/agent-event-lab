"""Read-only timing and charge checks for one portable trial, independent of task scoring.

Call audit(d, scene) on the original dicts. Times are trial-relative. admission is
the sender's accepted_us (post returned), not the millisecond event.at. Activity
is [start_us, end_us), never GPU utilisation. stream_est uses the inner client's
rounded time to first nonblank content and the outer call end, not token samples.
"""
from collections import Counter
from hashlib import sha256
import json


def _nat(x):
    return type(x) is int and x >= 0


def _pair(row):
    v = row.get("usage")
    if isinstance(v, (tuple, list)) and len(v) == 2 and all(map(_nat, v)) and v[0] > 0:
        return list(v)
    return None


def _usage(rows, live):
    paid = [p for row in rows if (p := _pair(row)) is not None]
    incoming, outgoing = (sum(p[k] for p in paid) for k in (0, 1))
    unknown = len(rows) - len(paid)
    return dict(calls=len(rows), known_input=incoming, known_output=outgoing,
                known_tokens=incoming + outgoing, unknown=unknown,
                total=incoming + outgoing if live and not unknown else None)


def _match(calls, provider):
    """Calls start in one order and may be reaped in another. Match one to one."""
    def fits(q, p):
        if not q["timed"] or not _nat(p.get("start")) or not _nat(p.get("end")):
            return False
        reasons = ("error", "provider_error", "cancelled") if q["error"] else (q["finish"],)
        return (p.get("kind") == q["kind"] and p.get("ready") == q["ready_ms"]
                and q["ready_ms"] <= p["start"] <= q["start_us"] // 1000
                and p["end"] >= q["end_us"] // 1000 and p.get("finish_reason") in reasons
                and p.get("items") == len(q["rows"]) and p.get("bytes") == q["bytes"]
                and _pair(p) == q["usage"])

    choices = [[j for j, p in enumerate(provider) if fits(q, p)] for q in calls]
    used = {}

    def place(i, seen):
        for j in choices[i]:
            if j not in seen:
                seen.add(j)
                if j not in used or place(used[j], seen):
                    used[j] = i
                    return True
        return False

    for i, q in enumerate(calls):
        q.update(provider_index=None, candidates=len(choices[i]))
        place(i, set())
    for j, i in used.items():
        calls[i]["provider_index"] = j + 1
    return [j + 1 for j in range(len(provider)) if j not in used]


def _snapshot(t, i, calls, live):
    if not _nat(t):
        return None
    active = [q for q in calls if q["timed"] and q["start_us"] <= t < q["end_us"]]
    prior = [q for q in active if q["rows"] and max(q["rows"]) < i]
    stream = [q for q in active if q["first_us_est"] is not None and q["first_us_est"] <= t]
    return dict(event=sum(q["kind"] == "event" for q in active),
                chat=sum(q["kind"] == "chat" for q in active),
                prior_event=sum(q["kind"] == "event" for q in prior),
                prior_chat=sum(q["kind"] == "chat" for q in prior),
                active=[q["number"] for q in active],
                self_calls=[q["number"] for q in active if i in q["rows"]],
                paid=[q["number"] for q in active if live and q["usage"] and q["provider_index"]],
                stream_est=[q["number"] for q in stream],
                stream_unknown=[q["number"] for q in active if q["first_us_est"] is None],
                rounding_edge=[q["number"] for q in active if q["first_us_est"] is not None
                               and abs(t - q["first_us_est"]) <= 500])


def audit(d, scene):
    """Return serialisable evidence. ok is accounting/clock validity, not task success.

    Call the original identity and scoring functions separately where applicable.
    For selective only, check the additional ballot subset and all-row vote coverage.
    Provider indices and request numbers are 1-based. A possible match is not a
    unique identity when candidates > 1. Failed runs retain any known charges.
    """
    steps, clocks, ledger = scene["steps"], d["input_clock"], d["ledger"]
    requests, provider = d["requests"], d["provider_calls"]
    live, slots, method = d["live"], d["slots"], d["method"]
    errors, rows, owners, calls, sweep = [], [], {}, [], []
    expected = [i for i, s in enumerate(steps, 1) if s[1] not in ("owner", "once")]
    raw = json.dumps(scene, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if (d["scene"] != scene["id"] or d["input"] != sha256(raw.encode()).hexdigest()
            or d["external"] != expected):
        errors.append("input")
    ingress = d["ingress"]
    if not (len(clocks) == len(ledger) == len(steps) == ingress["accepted"] == ingress["consumed"]
            and ingress["complete"] and not ingress["rejected"]):
        errors.append("ingress")
    previous = turn = slip = 0
    for i, (plan, kind, *_) in enumerate(steps, 1):
        c = clocks[i-1] if i <= len(clocks) else {}
        entry = ledger[i-1] if i <= len(ledger) else {}
        event = entry.get("event", {})
        offer, accepted, at = c.get("offered_us"), c.get("accepted_us"), event.get("at")
        if not (c.get("i") == entry.get("i") == i and entry.get("kind") == kind
                and c.get("plan_ms") == plan and all(map(_nat, (offer, accepted, at)))
                and previous <= offer <= accepted <= d["stop_us"] and plan*1000 <= offer
                and offer//1000 <= at <= accepted//1000):
            errors.append(f"clock:{i}")
        if _nat(accepted):
            previous = accepted
            slip = max(slip, abs(accepted - plan*1000))
        owner = None
        if kind in ("owner", "once"):
            turn += 1
            owner = turn
            owners[turn] = i
            if event.get("seq") != turn:
                errors.append(f"owner:{i}")
        rows.append(dict(i=i, kind=kind, owner=owner, plan_ms=plan, offered_us=offer,
                         accepted_us=accepted, admitted_ms=at))
    clock_ok = not errors
    same_speed = clock_ok and slip <= 60000
    if slip > 60000:
        errors.append("slip")
    previous = 0
    selected = []
    for n, r in enumerate(requests, 1):
        k, seq = r.get("kind"), r.get("owner")
        refs = [owners[seq]] if k == "chat" and seq in owners else list(r.get("rows", ()))
        if (r.get("number") != n or k not in ("chat", "event") or not refs or
                (k == "chat" and seq not in owners) or (k == "event" and any(i not in expected for i in refs))):
            errors.append(f"source:{n}")
        prompt = r["messages"]
        if method == "selective" and k == "event":
            selected.extend(refs)
            try:
                item, = refs
                data = json.loads(prompt[1]["content"])
                facts = dict(data["1"])
                facts.pop("settings")
                facts.pop("connection", None)
                if set(data) != {"1"} or facts != ledger[item-1]["facts"]:
                    errors.append(f"ballot:{n}")
            except (KeyError, IndexError, TypeError, ValueError):
                errors.append(f"ballot:{n}")
        ready, start, end = r.get("ready_ms"), r.get("start_us"), r.get("end_us")
        timed = (all(map(_nat, (ready, start, end))) and previous <= start < end <= d["stop_us"]
                 and ready*1000 <= start)
        offers = [rows[i-1]["offered_us"] for i in refs if _nat(i) and 1 <= i <= len(rows)]
        offered = max(offers) if offers and all(map(_nat, offers)) else None
        if not timed or offered is None or offered > start:
            errors.append(f"time:{n}")
        if timed:
            previous = start
            sweep.extend(((start, 1), (end, -1)))
        first = r.get("first_ms")
        first_est = None
        if first is not None:
            if not timed or not _nat(first) or first*1000 > end - start + 500:
                errors.append(f"first:{n}")
            elif live:
                first_est = start + first*1000
        pair = _pair(r)
        if r.get("usage") is not None and pair is None:
            errors.append(f"usage:{n}")
        calls.append(dict(number=n, kind=k, rows=refs, owner=seq, ready_ms=ready,
                          start_us=start, end_us=end, first_ms=first, first_us_est=first_est,
                          queue_us=start-ready*1000 if timed else None,
                          offer_to_start_us=start-offered if timed and offered is not None else None,
                          service_us=end-start if timed else None, timed=timed, usage=pair,
                          error=r.get("error"), finish=r.get("finish"),
                          bytes=sum(len(m["content"].encode()) for m in prompt)))
    if method == "selective" and (len(set(selected)) != len(selected)
                                  or Counter(v["i"] for v in d["votes"]) != Counter(expected)):
        errors.append("selective_coverage")
    active = peak = 0
    for _, delta in sorted(sweep):
        active += delta
        peak = max(active, peak)
    peak_ok = len(sweep) == len(calls)*2 and peak == d["peak"] <= slots and slots in (1, 2)
    if not peak_ok:
        errors.append("peak")
    unmatched = _match(calls, provider)
    matched = (not unmatched and all(q["provider_index"] for q in calls)
               and all((p.get("usage") is None or _pair(p) is not None)
                       and _nat(p.get("end")) and p["end"] <= d["stop_us"]//1000 for p in provider)
               and ("failure" in d or d.get("summary", {}).get("calls") == len(calls)))
    if not matched:
        errors.append("provider")
    usage, provider_usage = _usage(requests, live), _usage(provider, live)
    if not matched:
        usage["total"] = None
    if live and usage["unknown"]:
        errors.append("unknown_usage")
    failures = [q["number"] for q in calls if q["error"] or q["finish"] not in (None, "stop")]
    for row in rows:
        row["offer"] = _snapshot(row["offered_us"], row["i"], calls, live)
        row["admission"] = _snapshot(row["accepted_us"], row["i"], calls, live)
    return dict(ok=not errors and not d.get("failure") and not failures, errors=errors,
                scene=d["scene"], method=method, slots=slots, live=live, failure=d.get("failure"),
                clock_ok=clock_ok, same_speed=same_speed, slip_us=slip if clocks else None,
                peak=peak, peak_ok=peak_ok, provider_match=matched, unmatched_provider=unmatched,
                usage=usage, provider_usage=provider_usage, failed_calls=failures, calls=calls, rows=rows)
