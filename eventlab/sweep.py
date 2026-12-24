"""Balanced comparisons within each scenario. No random sampling or hidden labels."""
from itertools import product

from .feeds import SCENES, stream
from .runtime import METHODS, simulate
from .scoring import measure, percentile


def sweep():
    grid, raw = [], {}
    for scene in SCENES:
        duplicates = (0, 50, 90) if scene in ("change", "flood") else (0,)
        for slots, service, window, duplicate in product((1, 2), (150, 350, 900),
                                                           (200, 400, 800), duplicates):
            events = stream(scene, duplicate=duplicate)
            settings = dict(slots=slots, service=service, window=window)
            cell = dict(scene=scene, duplicate=duplicate, **settings, methods={})
            for method in METHODS:
                run = simulate(events, method=method, **settings)
                m = measure(run, scene)
                cell["methods"][method] = m
                store = raw.setdefault(method, dict(first=[], delays=[]))
                store["first"].extend(c["first"] for c in run["chats"])
                store["delays"].extend(m["latencies"])
            grid.append(cell)
    summary = {}
    for method in METHODS:
        items = [c["methods"][method] for c in grid]
        summary[method] = {k: sum(m[k] for m in items)
                           for k in ("requests", "expected", "timely", "late", "missed",
                                     "bad", "stale", "optional", "chat_count", "content_bytes")}
        summary[method].update(
            alert_p95=percentile(raw[method]["delays"], .95),
            chat_p95=percentile(raw[method]["first"], .95),
        )
    return {"settings": len(grid), "summary": summary, "grid": grid}
