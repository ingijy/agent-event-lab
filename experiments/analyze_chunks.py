"""Measure availability of provisional votes. Never deliver incomplete output."""
import argparse
from collections import Counter, defaultdict
import json
from math import isfinite
from pathlib import Path
import re

from .analyze_factors import ROOT, changes, reconcile, verified_trials
from .analyze_guard import distribution
from .analyze_mixed import summarize
from .analyze_roles import check
from .factors import CHUNK_LIMITS, chunks
from .run_joint import clock_bounds

ENTRY = re.compile(r'\s*"([1-8])"\s*:\s*"(是|否)"\s*([,}])')


def prefix(text, size):
    """Read only consecutive complete members, never guess a missing delimiter."""
    part = text.lstrip()
    if not part.startswith("{"):
        return []
    at, result = 1, []
    for i in range(1, size + 1):
        match = ENTRY.match(part, at)
        if (not match or int(match[1]) != i or match[3] != ("," if i < size else "}")):
            break
        result.append(match[2])
        at = match.end()
    return result


def observe(a, size):
    pieces = a["chunks"]
    last, text, first, votes, whole = a["start_ms"], "", None, {}, None
    for stamp, content in pieces:
        check(type(stamp) in (int, float) and isfinite(stamp) and last <= stamp <= a["end_ms"]
              and type(content) is str and content, "invalid chunk")
        text += content
        last = stamp
        if first is None and content.strip():
            first = stamp
        if size:
            for i, value in enumerate(prefix(text, size), 1):
                votes.setdefault(i, (stamp, value))
            # This retrospective bound includes no [DONE] or usage requirement.
            if whole is None and text.strip() == a["text"]:
                whole = stamp
    check(first is not None and text.strip() == a["text"] and first-a["start_ms"]+.502 >= a["first_ms"],
          "inconsistent chunk timeline or reconstruction")
    if size:
        final = json.loads(a["text"])
        check(whole is not None and all(final[str(i)] == value and stamp <= whole
                                        for i, (stamp, value) in votes.items()), "invalid vote attribution")
    return votes, whole


def boundary(stamp, bounds, due):
    if stamp is None:
        return "unreadable"
    low, high = bounds
    if stamp+.001-low < due+1:
        return "timely"
    if stamp-.001-high >= due+1:
        return "late"
    return "uncertain"


def measure(entries):
    counts = {"tp": Counter(), "fp": Counter()}
    lead, complete_lead = defaultdict(list), []
    frames = calls = recognizable = total = 0
    for row, events, outcome in entries:
        bounds = clock_bounds(row["run"]["calls"], row["attempts"], row["elapsed_ms"])
        arrivals = {e.key: e.at for e in events if e.source == "group"}
        selected = set()
        for a in row["attempts"]:
            frames += len(a["chunks"])
            keys = a["keys"] if a["kind"] == "event" else []
            votes, whole = observe(a, len(keys))
            if not keys:
                continue
            calls += 1
            total += len(keys)
            recognizable += len(votes)
            complete_lead.append(round(a["end_ms"]-whole, 3))
            final = json.loads(a["text"])
            for i, key in enumerate(keys, 1):
                n = int(key.removeprefix("m-"))
                if final[str(i)] == "否":
                    continue
                check(n in outcome["chosen"] and n not in selected and final[str(i)] == "是", "wrong selection")
                selected.add(n)
                tag = "tp" if n in outcome["need"] else "fp"
                due = arrivals[key] + 1500
                count = counts[tag]
                stamp = votes[i][0] if i in votes else None
                if stamp is not None:
                    lead[tag].append(round(a["end_ms"]-stamp, 3))
                original = "timely" if outcome["chosen"][n] <= 1500 else "late"
                count[original] += 1
                for mark, t in (("vote", stamp), ("whole", whole)):
                    state = boundary(t, bounds, due)
                    check(original == "late" or state != "late", "fragment appeared after delivery")
                    count[mark+"_"+state] += 1
                    if original == "late":
                        count[mark+"_was_late_"+state] += 1
        check(selected == outcome["chosen"].keys(), "missing selected vote")
    return dict(frames=frames, group_calls=calls, recognized=recognizable, votes=total,
                whole_lead=distribution(complete_lead),
                **{k: dict(counts=dict(c), lead=distribution(lead[k])) for k, c in counts.items()})


def report(cases):
    methods, difference = {}, {}
    for arm in "BD":
        pair = []
        for repeat in range(2):
            entries = [case[arm, repeat] for case in cases]
            items = [t[2] for t in entries]
            pair.append(items)
            s = summarize(items)
            s["chunks"] = m = measure(entries)
            for tag in ("tp", "fp"):
                c = m[tag]["counts"]
                check(s["group"][tag] == c.get("timely", 0)+c.get("late", 0), "denominator")
            check(s["group"]["in_time"] == m["tp"]["counts"].get("timely", 0), "score drift")
            methods[arm+str(repeat)] = s
        common = flipped = changed = 0
        for a, b in zip(*pair, strict=True):
            check(a["excluded"] == b["excluded"], "changed filter")
            x, y = a["signatures"], b["signatures"]
            shared = x.keys() & y.keys()
            common += len(shared)
            flipped += sum(x[k] != y[k] for k in shared)
            changed += x.keys() != y.keys()
        difference[arm] = dict(shared_requests=common, changed_outputs=flipped,
                               trials_with_different_inputs=changed, selections=changes(*pair))
    return dict(methods=methods, by_repeat=difference)


def analyze(path, root=ROOT):
    result, verified = verified_trials(path, root, "chunks", CHUNK_LIMITS, chunks)
    result["datasets"] = {d: report(cases) for d, cases in verified.items()}
    reconcile(result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--out", type=Path)
    group.add_argument("--check", type=Path)
    args = parser.parse_args()
    result = analyze(args.source)
    if args.check:
        check(result == json.loads(args.check.read_bytes()), "chunk summary mismatch")
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, allow_nan=False, sort_keys=True, indent=2)
            f.write("\n")
    print(result["total"])
    print("data mode calls tokens tp fp fn timely vote_gain whole_gain earlier_fp chat_p95")
    for data, study in result["datasets"].items():
        for name, method in study["methods"].items():
            t, g, m = method["total"], method["group"], method["chunks"]
            y, n = (m[k]["counts"] for k in ("tp", "fp"))
            print(data, name, t["calls"], t["known"], g["tp"], g["fp"], g["fn"], g["in_time"],
                  y.get("vote_was_late_timely", 0), y.get("whole_was_late_timely", 0),
                  n.get("vote_was_late_timely", 0), method["user"]["done"]["p95"])
