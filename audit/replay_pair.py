"""Local development comparison. Run once per stream, model and concurrency.

replay(events, emit) sends one detached event at a time on a LOGICAL clock.
The trusted adapter advances to at_ms, accepts the current event, then drains
after replay. Keep zero-based replay positions outside the policy. Pre-screen
payloads for future information. Never put labels in the input. Use isolated
adapters and record actual receipts, including repeated or incorrect ones.

CLI: replay_pair.py stream.json expected.json direct.json candidate.json
See test_replay_pair.py for synthetic input shapes. Expected rows are external
judgments in replay order. Each target specifies an absolute inclusive deadline.
First delivery counts for timing and correctness. Later ones are extras.
Call times are half-open intervals. Include retries and charge each call once.
The direct arm is one model attempt per input plus retries, not pure forwarding.
All attempts must have measured usage. model/environment/protocol should pin
the model settings, hardware and rules. Only use authorized shareable traces.
Binding checks establish consistency, not truth of the measurements. No model,
automatic acceptance threshold, cross-scenario pooling or persisted state.
"""
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sys


def require(ok, why):
    if not ok:
        raise ValueError(why)


def count(n):
    require(type(n) is int and 0 <= n < 10**15, "missing or invalid count")
    return n


def name(s):
    require(type(s) is str and 0 < len(s) <= 128 and s.strip() == s, "missing label")
    return s


def replay(events, emit):
    require(type(events) is list and events, "empty stream")
    for event in events:
        require(set(event) == {"at_ms", "source", "kind", "payload"}
                and event["kind"] in ("signal", "chat"), "event shape")
        name(event["source"])
        count(event["at_ms"])
    ordered = sorted(events, key=lambda e: e["at_ms"])  # stable on ties
    raw = json.dumps(ordered, sort_keys=True, separators=(",", ":"), allow_nan=False)
    for event in ordered:
        emit(deepcopy(event))
    return hashlib.sha256(raw.encode()).hexdigest()


def latency(values):
    v = sorted(values)
    return dict(n=len(v), p95_ms=v[(95*len(v)-1)//100] if v else None, max_ms=v[-1] if v else None)


def measure(arm, run, stream, targets, slots):
    require(run["arm"] == arm and run["complete"] is True and type(run["calls"]) is list
            and type(run["receipts"]) is list, "incomplete observation")
    require(type(run["seen"]) is list and all(type(i) is int for i in run["seen"])
            and run["seen"] == list(range(len(stream))), "missing or reordered inputs")
    calls, covered, edges = set(), set(), []
    first_calls = {}
    incoming = outgoing = failed = 0
    for call in run["calls"]:
        cid = name(call["id"])
        i = count(call["event"])
        first, last = count(call["start_ms"]), count(call["end_ms"])
        require(i < len(stream) and stream[i]["at_ms"] <= first < last
                and cid not in calls and type(call["ok"]) is bool, "invalid attempt")
        first_calls[i] = min(first_calls.get(i,first),first)
        covered.add(i)
        calls.add(cid)
        incoming += count(call["input"])
        outgoing += count(call["output"])
        failed += not call["ok"]
        if first < last:
            edges.extend([(first, 1), (last, -1)])
    meter=run.get("meter")
    if meter is not None:
        require(count(meter["calls"])==len(calls) and count(meter["input"])==incoming
                and count(meter["output"])==outgoing, "unreconciled usage")
    if arm == "direct":
        require(len(covered) == len(stream), "direct must attempt each event")
    active = peak = 0
    for _, delta in sorted(edges):  # end before start at a shared timestamp
        active += delta
        peak = max(peak, active)
    require(peak <= slots, "observed concurrency exceeds setup")

    issues, first_seen, delays, chats = [], set(), [], []
    critical_delays = []
    hits = critical_hits = critical_missed = chat_hits = 0
    for row in sorted(run["receipts"], key=lambda r: count(r["at_ms"])):
        i, to, at = count(row["event"]), name(row["to"]), row["at_ms"]
        require(i < len(stream) and at >= stream[i]["at_ms"] and type(row["correct"]) is bool,
                "unbound receipt")
        key = (i, to)
        if key not in targets or key in first_seen:
            issues.append((i, to, "extra"))
            continue
        first_seen.add(key)
        delay = at - stream[i]["at_ms"]
        delays.append(delay)
        if targets[key]["critical"]:
            critical_delays.append(delay)
        if stream[i]["kind"] == "chat":
            chats.append(delay)
        if at > targets[key]["by_ms"]:
            issues.append((i, to, "late"))
        if not row["correct"]:
            issues.append((i, to, "incorrect"))
        if row["correct"] and at <= targets[key]["by_ms"]:
            hits += 1
            critical_hits += targets[key]["critical"]
            chat_hits += stream[i]["kind"] == "chat"
    for i, to in sorted(targets.keys() - first_seen):
        critical_missed += targets[i, to]["critical"]
        issues.append((i, to, "missed"))
    waits = [t-stream[i]["at_ms"] for i,t in first_calls.items()]
    return dict(calls=len(calls), meter_matched=meter is not None, failed_calls=failed, first_call_delay=latency(waits),
                critical_latency=latency(critical_delays),
                critical_correct_on_time=critical_hits, input=incoming, output=outgoing,
                tokens=incoming + outgoing, peak_observed=peak, due=len(targets),
                critical_due=sum(t["critical"] for t in targets.values()), critical_missed=critical_missed,
                received=len(run["receipts"]), correct_on_time=hits, latency=latency(delays),
                chat_due=sum(stream[i]["kind"] == "chat" for i, _ in targets),
                chat_correct_on_time=chat_hits, chat_latency=latency(chats),
                **{k:sum(x[2] == k for x in issues) for k in ("extra","missed","late","incorrect")},
                failures=issues)


def compare(events, expected, direct, candidate):
    stream = []
    digest = replay(events, stream.append)
    for doc in (expected, direct, candidate):
        require(doc["stream_sha256"] == digest, "stream mismatch")
    for run in (direct, candidate):
        cfg = run["condition"]
        require(set(cfg) == {"archive", "model", "environment", "slots", "protocol"}
                and re.fullmatch("[a-f0-9]{64}", cfg["archive"])
                and count(cfg["slots"]) in (1, 2), "condition")
        for field in ("model", "environment", "protocol"):
            name(cfg[field])
    require(direct["condition"] == candidate["condition"] and expected["protocol"] == cfg["protocol"],
            "different conditions")
    rows, targets = expected["targets"], {}
    require(type(rows) is list and len(rows) == len(stream), "missing event judgment")
    for i, group in enumerate(rows):
        require(type(group) is list, "unknown judgment")
        for t in group:
            key = (i, name(t["to"]))
            require(key not in targets and count(t["by_ms"]) >= stream[i]["at_ms"]
                    and type(t["critical"]) is bool, "target")
            targets[key] = t
    a = measure("direct", direct, stream, targets, cfg["slots"])
    b = measure("candidate", candidate, stream, targets, cfg["slots"])
    saved = a["tokens"] - b["tokens"]
    before, after = Counter(a["failures"]), Counter(b["failures"])
    return dict(stream_sha256=digest, events=len(stream), baseline="per_event_model", condition=cfg, direct=a, candidate=b,
                meters_matched=a["meter_matched"] and b["meter_matched"],
                saved_tokens=saved, saved_fraction=saved/a["tokens"] if a["tokens"] else None,
                new_failures=sorted((after-before).elements()),
                absent_failures=sorted((before-after).elements()))


def owner_effect(result, *, source, model):
    """Project one approved compare() result. Never export participants, failures or stream IDs."""
    require(result["baseline"]=="per_event_model" and source in
            ("synthetic","replay","self_use","user_trial","public_input","controlled")
            and model in ("a","b","other","none"),"comparison scope")
    cfg=result["condition"]
    arms=result["direct"],result["candidate"]
    fields=["due","critical_due","critical_correct_on_time","critical_missed","chat_due",
            "chat_correct_on_time","missed","late","incorrect","extra","received","correct_on_time","failed_calls"]
    metered=all(x["meter_matched"] is True for x in arms)
    if metered:
        fields.append("tokens")
    metrics=[[k,*(count(arm[k]) for arm in arms)] for k in fields]
    for topic in ("critical","chat"):
        times=[x[topic+"_latency"]["p95_ms"] for x in arms]
        if None not in times:
            metrics.append([topic+"_p95_ms",*map(count,times)])
    require(re.fullmatch("[0-9a-f]{64}",cfg["archive"]) and count(cfg["slots"]) in (1,2),"pair identity")
    return dict(archive=cfg["archive"],effect=dict(baseline="per_event",model=model,source=source,
                concurrency=cfg["slots"],cases=count(result["events"]),metrics=metrics,metered=metered))


def unique(pairs):
    require(len(pairs) == len(dict(pairs)), "duplicate key")
    return dict(pairs)


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 5, "expected four inputs")
        data = [json.loads(Path(p).read_bytes(), object_pairs_hook=unique) for p in sys.argv[1:]]
        print(json.dumps(compare(*data), allow_nan=False))
    except (KeyError, ValueError, TypeError, OSError, RecursionError, OverflowError):
        sys.exit("Incomplete or inconsistent replay evidence. No comparison issued.")
