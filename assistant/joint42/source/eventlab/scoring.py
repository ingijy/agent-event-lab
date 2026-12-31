"""The only reader of scoring labels. Never imported by the scheduler."""
import json
import math
from collections import Counter
from functools import lru_cache
from .feeds import DATA


@lru_cache(maxsize=1)
def labels():
    return tuple(json.loads((DATA / file).read_text(encoding="utf-8"))
                 for file in ("labels.json", "optional.json"))


def percentile(values, q):
    if not values:
        return None
    return sorted(values)[math.ceil(len(values) * q) - 1]


def score(notices, required, optional=()):
    """One-to-one matching by subject, exact text and half-open validity window."""
    def matches(row, when, key, text):
        return (row[0] == key and row[1] == text and row[2] <= when and
                (row[-1] is None or when < row[-1]))

    counts = Counter()
    verdicts, times, used, seen_optional = [], [], set(), set()
    for n in notices:
        args = n["at"], n["key"], n["text"]
        hits = [i for i, row in enumerate(required) if matches(row, *args)]
        allowed = [i for i, row in enumerate(optional) if matches(row, *args)]
        if len(hits) + len(allowed) > 1:
            raise ValueError("ambiguous ground truth")
        if hits:
            index = hits[0]
            if index in used:
                verdict = "duplicate"
            else:
                used.add(index)
                times.append(args[0] - required[index][2])
                verdict = "timely" if args[0] <= required[index][3] else "late"
        elif allowed:
            verdict = "duplicate" if allowed[0] in seen_optional else "optional"
            seen_optional.add(allowed[0])
        else:
            past = any(row[0] == args[1] and row[1] == args[2] and row[-1] is not None
                       and args[0] >= row[-1] for row in (*required, *optional))
            verdict = "stale" if past else "wrong"
        counts[verdict] += 1
        verdicts.append(verdict)
    result = {k: counts[k] for k in ("timely", "late", "optional", "duplicate", "stale", "wrong")}
    bad = counts["duplicate"] + counts["stale"] + counts["wrong"]
    return dict(result, expected=len(required), missed=len(required) - len(used), bad=bad,
                rate_bad=bad / len(notices) if notices else None,
                rate_timely=counts["timely"] / len(required) if required else None,
                delivered=len(notices), verdicts=verdicts, latencies=times,
                alert_p50=percentile(times, .5), alert_p95=percentile(times, .95))


def measure(run, scene=None):
    calls = run["calls"]
    chats = run["chats"]
    first = [c["first"] for c in chats if c["first"] is not None]
    total = None
    failures = run.get("failures", [])
    known = None
    if run["mode"] == "realtime":
        known = sum(sum(c["usage"]) for c in calls if c["usage"] is not None)
        if not failures and all(c["usage"] is not None for c in calls):
            total = known
    result = dict(
        provider_errors=len(failures), failed_chats=sum(f["kind"] == "chat" for f in failures),
        known_tokens=known,
        requests=len(calls), total_tokens=total, missing_usage=sum(c["usage"] is None for c in calls),
        content_bytes=sum(c["bytes"] for c in calls), peak=run["max_pending"],
        chat_count=len(chats), first_count=len(first), chat_p50=percentile(first, .5),
        state_reads=sum(c.get("route") == "state" for c in chats),
        chat_p95=percentile(first, .95),
        response_p95=percentile([c["done"] for c in chats], .95),
        substituted=sum(c["substituted"] for c in chats),
        last_ms=max((c["end"] for c in calls), default=0),
        invalid=run["invalid"], suppressed=run["dropped"],
        event_calls=sum(c["kind"] == "event" for c in calls),
        empty_event_calls=sum(c["kind"] == "event" and c.get("cards") == 0 for c in calls),
    )
    if "ingress" in run:
        ingress = run["ingress"]
        result.update(ingress_rejected=ingress["rejected"], ingress_complete=bool(
            ingress["complete"] and not ingress["rejected"] and ingress["accepted"] == ingress["consumed"]))
    if scene is not None:
        required, optional = labels()
        scored = score(run["notifications"], required[scene], optional.get(scene, ()))
        result.update(scored)
        # Matching used the pre-publication card text. A probe card can be
        # rewritten for the user to say that the reading is now expired; such
        # a notice must not be silently counted as a fresh HOT alert.
        qualified = sum(
            verdict == "timely" and n.get("display", n["text"]) != n["text"]
            for n, verdict in zip(run["notifications"], scored["verdicts"])
        )
        result["timely_fresh"] = scored["timely"] - qualified
        result["timely_qualified"] = qualified
        result["display_changed"] = sum(n.get("display", n["text"]) != n["text"]
                                         for n in run["notifications"])
    return result


def savings(metrics, baseline):
    d, b = metrics["total_tokens"], baseline["total_tokens"]
    if (d is None or not b or metrics["invalid"] or baseline["invalid"]
            or not metrics.get("ingress_complete", True) or not baseline.get("ingress_complete", True)):
        return None
    return 1 - d / b
