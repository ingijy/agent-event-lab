"""Client aborts are attempts without a final bill. Keep them in the denominator."""
import argparse
from pathlib import Path

from .analyze_guard import distribution
from .analyze_mixed import laws
from .analyze_roles import check
from .record import cost
from .report_roles import read, verify_host
from .run_joint import recover
from .run_mixed import prepare, SOURCE
from .run_yield import LIMIT, NAME, ROOT
from .yielding import INTERRUPTED, OFFSETS, READY, Yielding, inputs, schedule


def billing(attempts):
    counts = cost(attempts)
    stopped = sum(a.get("finish_reason") == INTERRUPTED for a in attempts)
    return dict(**counts, client_stops=stopped,
                total=None if counts["missing"] or counts["failed"] or stopped else counts["known"])


def inspect(row, case, sample, wanted):
    check(all(row[k] == v for k, v in case.items()) and row["peak_client"] == 1 and not row["error"],
          "unexpected condition")
    events = inputs(case, sample)
    state = Yielding(case["arm"], sample["profiles"][case["role"]])
    run = recover(row, events, observer=state)
    stop = run["interruptions"]
    attempts, calls = row["attempts"], run["calls"]
    check(not run["invalid"] and not state.unstarted and len(attempts) == 2 + stop
          and stop in (0, 1) and not run["dropped"], "unbalanced work")
    check(type(row["discarded_bytes"]) is int and row["discarded_bytes"] >= 0
          and bool(row["discarded_bytes"]) == bool(stop), "missing abort marker")
    for i, a in enumerate(attempts):
        check(a["key_format"] == "local-v1" and "error" not in a, "failed or obsolete request")
        if i == 0 and stop:
            check(a["finish_reason"] == INTERRUPTED and a["usage"] is None and not a["text"],
                  "invalid local abort")
        else:
            check(a["finish_reason"] == "stop" and a["text"].strip() and a["usage"] and len(a["usage"]) == 2
                  and all(type(x) is int and x >= 0 for x in a["usage"]) and 0 < a["usage"][0] < 4096,
                  "incomplete successful record")
    q, = run["chats"]
    check(q["at"] == events[-1].at and not q["substituted"] and not q.get("route")
          and 0 <= q["wait"] <= q["first"] <= q["done"] + 1, "invalid ordinary request")
    c, = [c for c in calls if c["kind"] == "event" and c["finish_reason"] == "stop"]
    review, = [a for a in attempts if a["kind"] == "event" and a["finish_reason"] == "stop"]
    ask, = [a for a in attempts if a["kind"] == "chat"]
    check(c["items"] == c["cards"] == 8 and c["ready"] == READY, "unequal background contract")
    if stop:
        check(case["arm"] == "Y" and [a["kind"] for a in attempts] == ["event", "chat", "event"]
              and all(attempts[0][k] == review[k] for k in ("input_sha256", "schema_sha256", "keys", "ready"))
              and calls[0]["start"] <= q["at"] <= calls[0]["end"] <= calls[1]["start"] <= c["start"],
              "redo mismatch or no pending question")
    check(all(a["end_ms"] <= b["start_ms"] for a, b in zip(attempts, attempts[1:])), "client overlap")
    indices = {f"group/{e.key}": i for i, e in enumerate(events[:-1])}
    selected = set()
    for n in run["notifications"]:
        i = indices[n["key"]]
        check(i not in selected and n["text"] == n["display"] == events[i].value and n["at"] == c["end"],
              "premature or duplicate alert")
        selected.add(i)
    correct = sorted(selected & wanted)
    return dict(**case, input_sha256=[review["input_sha256"], review["schema_sha256"], ask["input_sha256"]],
                chosen=sorted(selected), positives=len(wanted), tp=len(correct), fp=len(selected-wanted),
                fn=len(wanted-selected), in_time=sum(c["end"] - events[i].at <= 1500 for i in correct),
                stop=stop, done=q["done"], wait=q["wait"], first=q["first"], after_start=q["done"]-q["wait"],
                review=c["end"]-READY, exact=q["answer"].strip() == "49", discarded_bytes=row["discarded_bytes"],
                first_discarded_ms=attempts[0]["first_ms"] if stop else None,
                stop_after_question=calls[0]["end"]-q["at"] if stop else None, cost=billing(attempts))


def group(items):
    return dict(n=len(items), **{k: sum(x[k] for x in items) for k in
                ("stop", "exact", "positives", "tp", "fp", "fn", "in_time", "discarded_bytes")},
                **{k: distribution([x[k] for x in items]) for k in
                   ("done", "wait", "first", "after_start", "review", "first_discarded_ms", "stop_after_question")})


def compare(pairs):
    for a, b in pairs:
        check(a["arm"] == "W" and b["arm"] == "Y" and all(a[k] == b[k] for k in
              ("role", "offset", "repeat", "input_sha256", "positives")), "unpaired work")
    differences = {k: distribution([b[k] - a[k] for a, b in pairs]) for k in
                   ("done", "review", "wait", "after_start")}
    return dict(n=len(pairs), faster=sum(b["done"] < a["done"] for a, b in pairs),
                slower=sum(b["done"] > a["done"] for a, b in pairs), delta=differences,
                changed=sum(a["chosen"] != b["chosen"] for a, b in pairs),
                flips=sum(len(set(a["chosen"]) ^ set(b["chosen"])) for a, b in pairs),
                W=group([a for a, _ in pairs]), Y=group([b for _, b in pairs]))


def analyze(path):
    rows, sha = read(path)
    h, end = rows[0], rows[-1]
    verify_host(h["host"], 1, NAME)
    check([r["kind"] for r in rows] == ["host", "warmup"] + (["sample"] + ["trial"]*4)*14
          + ["complete"], "partial study")
    check(h["source"] == SOURCE["example"][1] and h["schema"] and h["temperature"] == 0 and h["max_tokens"] == 256
          and end["runner_parallel"] == [1] and not end["warnings"], "conditions")
    samples = rows[2:-1:5]
    for i, s in enumerate(samples):
        check(s["index"] == i*4 and s["valid"] and s["runner_parallel"] == [1]
              and s["resident"] == samples[0]["resident"] and s["resident"]["size"] == s["resident"]["size_vram"],
              "resource stop")
    data = prepare("example", ROOT)
    example, = data["example"]
    truth = laws(ROOT, data)["example"]
    by_case, arms = {}, {"W": [], "Y": []}
    for case, r in zip(schedule(), (x for x in rows if x["kind"] == "trial"), strict=True):
        decision = inspect(r, case, example, {i for i in truth[case["role"]] if i < 8})
        by_case.setdefault((case["repeat"], case["offset"], case["role"]), {})[case["arm"]] = decision
        arms[case["arm"]].extend(r["attempts"])
    pairs = [(z["W"], z["Y"]) for _, z in sorted(by_case.items())]
    warm, = rows[1]["attempts"]
    bill = billing([a for r in rows for a in r.get("attempts", [])])
    check(len(pairs) == 28 and bill["calls"] == end["calls"] == 113 + bill["client_stops"] <= LIMIT
          and not bill["failed"] and bill["missing"] == bill["client_stops"]
          and warm["finish_reason"] == "stop" and warm["usage"], "incomplete ledger")
    return dict(sha256=sha, total=bill, warmup=billing([warm]), bills={k: billing(a) for k, a in arms.items()},
                overall=compare(pairs), by_offset={str(t): compare([p for p in pairs if p[0]["offset"] == t])
                                                   for t in OFFSETS},
                interrupted=compare([p for p in pairs if p[1]["stop"]]),
                elapsed=end["elapsed"], max_temp=max(x["sample"]["temp_c"] for x in samples),
                min_ram=min(x["sample"]["available_mib"] for x in samples), pairs=pairs)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    result = analyze(p.parse_args().source)
    print("all", result["total"], "including warmup", result["warmup"])
    for k in ("W", "Y"):
        print(k, result["bills"][k], result["overall"][k])
    print("offset n stopped faster slower changed | mean W and Y completion | mean W and Y review")
    for k, group_ in {"all": result["overall"], "stopped": result["interrupted"], **result["by_offset"]}.items():
        print(k, group_["n"], group_["Y"]["stop"], group_["faster"], group_["slower"], group_["changed"],
              *[group_[arm][item]["mean"] for item in ("done", "review") for arm in ("W", "Y")])
