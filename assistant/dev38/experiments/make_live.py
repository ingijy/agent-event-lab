"""Generate a single offline interactive explanation from the public measured traces."""
import argparse
import json
from pathlib import Path

from .analyze_guard import analyze as guard_summary
from .analyze_live import analyze
from .analyze_roles import check
from .report_roles import read
from .run_joint import single_read_entries
from .run_live import decode

HERE = Path(__file__).parent
EVIDENCE = HERE.parent / "evidence"


def extract(row, events, report):
    # A read may share a tick with the next arrival; recover the last complete input prefix.
    run = row["run"]
    chat, = [x for x in run["chats"] if x.get("route") != "state"]
    q, = [x for x in run["chats"] if x.get("intent") == "mentions" and x["at"] < 1000]
    gate, = [x for x in run["chats"] if x.get("intent") == "place" and x["at"] > 2000]
    urgent, = [i for i, e in enumerate(events, 1) if e.key == "urgent"]
    end = q["at"] + q["done"]
    reads = single_read_entries(row["timeline"])
    if reads:
        ordinal = [r for r in run["chats"] if r.get("route") == "state"].index(q)
        _, _, written_at, count, _ = reads[ordinal]
        check(written_at == end, "different read time")
    else:
        i, = [i for i, t in enumerate(row["timeline"]) if t[0] == "read" and t[2] == end]
        kind, _, count = row["timeline"][i-1]
        check(kind == "flush", "unknown read prefix")
    return dict(arm=row["arm"], at=chat["at"], wait=chat["wait"], done=chat["done"], first=chat["first"],
                answer=chat["answer"], tokens=report["known"], gate=gate,
                digest=run["digests"][0]["text"], digestAt=run["digests"][0]["at"],
                digestStart=next((c["start"] for c in run["calls"] if c["kind"] == "digest"), None),
                check=dict(at=q["at"], end=end, inbox=events[urgent-1].at, total=count, letter=urgent,
                           answer=q["answer"], seen=count >= urgent),
                deliveries=[dict(at=x["at"], text=x["display"]) for x in run["notifications"]])


def dataset():
    path = EVIDENCE / "live-8b.jsonl"
    result = analyze(path)
    check(result == json.loads((EVIDENCE / "live-summary.json").read_text(encoding="utf-8")), "summary differs")
    raw, digest = read(path)
    groups = {}
    for n, x in result["sizes"].items():
        trials = [r for r in raw if r["kind"] == "trial" and str(r["burst"]) == n]
        events = decode(trials[0]["stamps"], int(n))
        runs = [extract(r, events, s) for r, s in zip(trials, [x["capture"], *x["matched"]], strict=True)]
        groups[n] = dict(source=x["source"], gate=next(e.at for e in events if e.source == "organizer"),
                         captured=runs[0], pairs=[runs[1:3], runs[3:]])
    guard = guard_summary(EVIDENCE / "guard-8b.jsonl")
    check(guard == json.loads((EVIDENCE / "guard-summary.json").read_text(encoding="utf-8")),
          "guard summary differs")
    check(all(x["same_input"] for x in guard["comparisons"]), "not a matched test")
    return dict(groups=groups, digest=digest, bill=result["total"],
                guard={k: guard[k] for k in ("arms", "comparisons", "sha256", "total")})


def render():
    template = (HERE / "live.html").read_text(encoding="utf-8")
    payload = json.dumps(dataset(), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return template.replace("__MEASURED_TRACES__", payload.replace("<", "\\u003c"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    text = render()
    with args.out.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    print(args.out)
