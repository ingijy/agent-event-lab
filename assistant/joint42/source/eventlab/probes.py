"""Timing probes for behaviour *outside* the original alert scorecard."""
import json
from .domain import Event
from .feeds import board
from .runtime import simulate


def crossing(detail=False):
    """Vary time of correction, including both sides of each completion boundary."""
    n = stale = initial = 0
    timings = {}
    for service in (150, 350, 900):
        for slots in (1, 2):
            timings[f"{slots}/{service}"] = rows = []
            for t in range(0, 1001, 10):
                # At time zero the two authorities disagree. In that case ask to verify.
                question = Event(30, "chat", "q", 1, "现在去哪个门？")
                update = Event(t, "organizer", "gate", 1, "北门")
                events = sorted([board(), question, update], key=lambda e: e.at)
                run = simulate(events, method="hybrid", slots=slots, service=service)
                row, = run["chats"]
                expected = "集合地点为南门。"
                if t == 0:
                    expected = "集合地点有冲突，请核实。"
                elif t <= row["at"] + row["done"]:
                    expected = "集合地点为北门。"
                n += 1
                actual = row["answer"].removeprefix("生成期间状态有变化。最新记录：")
                stale += int(actual != expected)
                initial += int(row["at_start"] != expected)
                rows.append([row["at_start"], row["answer"], row["at"] + row["done"]])
    if detail:
        return timings
    return dict(runs=n, start_snapshot_wrong_at_end=initial, wrong_when_delivered=stale)


def sensor():
    """One recovery event every 10 ms of exposure, then no recovery and dropout."""
    def event(at, i, reading):
        return Event(at, "probe", "case", i+1, str(reading))

    start = [event(i*40, i, 34) for i in range(3)]
    out = {}
    for method in ("relay", "stable"):
        sends = []
        for duration in range(0, 1001, 10):
            end = 80 + duration
            events = start + [event(t, 3+i, 34) for i, t in enumerate(range(120, end, 40))]
            events.append(event(end, len(events), 27))
            if simulate(events, method=method)["notifications"]:
                sends.append(duration)
        out[method] = dict(
            recovery_runs=101, sent=len(sends), first_duration=min(sends, default=None),
            sent_after_dropout=bool(simulate(start, method=method)["notifications"]),
        )
    sparse = [event(t, i, 34) for i, t in enumerate((0, 50000, 80000))]
    out["sparse_alerts"] = len(simulate(sparse, method="stable")["notifications"])
    return out


if __name__ == "__main__":
    print(json.dumps({"chat": crossing(), "sensor": sensor()}, indent=2))
