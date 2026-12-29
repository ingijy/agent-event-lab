"""Create a local, source-backed walk through the queueing trade-off."""
import argparse
import json
from pathlib import Path

from .analyze_mixed import laws
from .analyze_roles import check
from .analyze_split import analyze as split
from .analyze_yield import analyze as yielding
from .record import cost
from .report_roles import read
from .run_mixed import prepare
from .yielding import INTERRUPTED, OFFSETS, READY, inputs

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "evidence"


def example_row(row, criteria, events):
    run = row["run"]
    q, = run["chats"]
    ids = {"group/" + e.key: n for n, e in enumerate(events[:-1], 1)}
    alerts = {}
    for item in run["notifications"]:
        i = ids[item["key"]]
        check(item["display"] == events[i-1].value and i not in alerts, "invalid alert")
        alerts[i] = item["at"]
    calls = []
    for c, a in zip(run["calls"], row["attempts"], strict=True):
        label = "chat" if c["kind"] == "chat" else "cut" if c["finish_reason"] == INTERRUPTED else "group"
        numbers = [int(k[2:])+1 for k in a["keys"]] if c["kind"] == "event" else []
        calls.append(dict(kind=label, numbers=numbers, ready=c["ready"], start=c["start"], end=c["end"],
                          tokens=sum(a["usage"]) if a["usage"] is not None else None))
    bill = cost(row["attempts"])
    check(q["at"] == events[-1].at and q["answer"].strip() == "49", "teaching example changed")
    return dict(calls=calls, wait=q["wait"], done=q["done"], alerts=alerts, missing=bill["missing"],
                tokens=bill["known"], discarded=row.get("discarded_bytes", 0),
                timely=sum(i in alerts and alerts[i]-events[i-1].at <= 1500 for i in criteria),
                fp=len(alerts.keys()-set(criteria)), fn=len(set(criteria)-alerts.keys()))


def dataset():
    sources = prepare("example", ROOT)
    sample, = sources["example"]
    truth = [[i+1 for i in sorted(s) if i < 8] for s in laws(ROOT, sources)["example"]]
    groups = [{} for _ in range(28)]
    digests = {}
    for study, file, analyze in (("yield", "yield-8b", yielding), ("split", "split-public-8b", split)):
        path = DIR / (file + ".jsonl")
        stats = analyze(path)
        rows, digest = read(path)
        check(digest == stats["sha256"], "evidence changed")
        if study == "split":
            check(stats == json.loads((DIR / "split-public-summary.json").read_bytes()), "split drift")
        digests[study] = digest
        for r in rows:
            if r["kind"] != "trial":
                continue
            if study == "yield":
                ix = r["repeat"]*14 + OFFSETS.index(r["offset"])*2 + r["role"]
                tag = r["arm"]
            else:
                ix, tag = r["case"], r["split"]
            case = dict(offset=OFFSETS[(ix//2) % 7])
            check(tag not in groups[ix], "duplicate trial")
            groups[ix][tag] = example_row(r, truth[ix % 2], inputs(case, sample))
    check(all(set(g) == set("WYABC") for g in groups), "missing comparison")
    return dict(trials=groups, hashes=digests, offsets=OFFSETS, roles=sample["profiles"], need=truth,
                messages=sample["messages"][:8], arrivals=[e.at for e in inputs(dict(offset=0), sample)[:-1]],
                ready=READY)


def render():
    doc = Path(__file__).with_name("slot.html").read_text(encoding="utf-8")
    safe = json.dumps(dataset(), ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    check(doc.count("__SLOT_TRIALS__") == 1, "template changed")
    return doc.replace("__SLOT_TRIALS__", safe)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    destination = parser.parse_args().out
    page = render()
    with destination.open("x", encoding="utf-8", newline="\n") as f:
        f.write(page)
    print(destination)
