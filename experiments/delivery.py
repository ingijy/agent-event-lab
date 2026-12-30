"""Read-only secondary endpoints. Uses existing streams and outputs, never the runtime's State."""
import json
from collections import Counter
from itertools import product

from eventlab.domain import Event
from eventlab.feeds import stream
from eventlab.runtime import simulate
from eventlab.scoring import measure


def revision(at, method="hybrid", service=350, *, ordinary=False, keep_other=False):
    old = "演示请去南门"
    fresh = "地点更正为北门" if ordinary else "@我 地点更正为北门"
    rows = [Event(0, "group", "post", 1, old)]
    if keep_other:
        rows.insert(0, Event(0, "group", "other", 1, "雨具在前台"))
    rows.append(Event(at, "group", "post", 2, fresh))
    run = simulate(rows, method=method, service=service)
    return {
        "at": at, "ordinary": ordinary, "kept_other": keep_other,
        "stale": any(d["at"] >= at and old in d["text"] for d in run["digests"]),
        "old_before_edit": any(d["at"] < at and old in d["text"] for d in run["digests"]),
        "corrected": (any(fresh in d["text"] for d in run["digests"]) if ordinary
                      else any(n["display"] == fresh for n in run["notifications"])),
        "other_visible": any("雨具在前台" in d["text"] for d in run["digests"]),
        "calls": len(run["calls"]),
    }


def secondary():
    sensor, questions = Counter(), Counter()
    for slots, service, window, dup in product((1, 2), (150, 350, 900), (200, 400, 800), (0, 50, 90)):
        opts = dict(slots=slots, service=service, window=window, method="hybrid")
        change = stream("change", duplicate=dup)
        run = simulate(change, **opts)
        verdicts = measure(run, "change")["verdicts"]
        for n, verdict in zip(run["notifications"], verdicts):
            if n["key"] == "case":
                age = n["at"] - max(e.issued for e in change if e.source == "probe" and e.at <= n["at"])
                sensor[("historical_" if age > 100 else "current_") + verdict] += 1
                sensor["unmarked_expiry"] += int(age > 100 and "过期" not in n["display"])
        run = simulate(stream("flood", duplicate=dup), **opts)
        questions["expected"] += 1
        questions["timely_alerts"] += measure(run, "flood")["timely"]
        questions["answered"] += len(run["chats"])
        questions["quotes_request"] += int(any(
            "@我 样机演示提前，请到场" in chat["answer"] for chat in run["chats"]))
    edits = [revision(at, ordinary=ordinary) for at, ordinary in
             product((1900, 2100, 2350, 2351), (False, True))]
    return dict(sensor=sensor, questions=questions, digest=edits)


if __name__ == "__main__":
    print(json.dumps(secondary(), indent=2, ensure_ascii=False))
