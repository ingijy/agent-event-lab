"""Counterexample to treating a small request count as sufficient evidence."""
import json
from .domain import Event
from .feeds import noise
from .runtime import simulate
from .scoring import measure


def hidden(count=5000, kind="explicit", rank=0):
    """Inject at the start, middle or end. No labels or urgency field enter the engine."""
    if not 0 <= rank < count:
        raise ValueError("insertion rank out of range")
    message = {
        "explicit": "@我 请马上确认会场变更",
        "implicit": "今天负责演示的同学，麻烦马上确认会场变更",
        "ordinary": "今天负责演示的同学已经确认会场变更",
    }[kind]
    events = list(noise(count, 0))
    old = events[rank]
    events[rank] = Event(old.at, old.source, old.key, old.seq, message)
    events.append(Event(190, "chat", "q", 1, "有什么新消息？"))
    return events, message


def pressure(count=5000, with_topic=False):
    """Assume the fixture's user is the designated presenter, outside runtime inputs."""
    rows = {}
    for kind in ("explicit", "implicit", "ordinary"):
        hits = details = 0
        for index in [0, count // 2, count-1]:
            events, needle = hidden(count, kind, index)
            if with_topic:
                events.insert(0, Event(0, "control", "prefs", 1, "关注群里关于演示的请求"))
            run = simulate(events, method="hybrid")
            hits += int(any(n["text"] == needle for n in run["notifications"]))
            details += int(any(needle in d["text"] for d in run["digests"]))
        rows[kind] = {"runs": 3, "expected_push": 0 if kind == "ordinary" else 3,
                      "observed_push": hits, "quoted_in_mock_digest": details}
    return rows


def compare(count=5000):
    events, needle = hidden(count, "explicit", count // 2)
    rows = {}
    for method in ("fifo", "direct", "batch", "delta", "hybrid"):
        run = simulate(events, method=method)
        metrics = measure(run)
        rows[method] = {k: metrics[k] for k in ("requests", "content_bytes", "peak", "chat_p95")}
        rows[method]["pushed_at_ms"] = next(
            (n["at"] for n in run["notifications"] if n["text"] == needle), None)
    return rows


if __name__ == "__main__":
    print(json.dumps({"position": pressure(), "topic": pressure(with_topic=True), "volume": compare()}, indent=2))
