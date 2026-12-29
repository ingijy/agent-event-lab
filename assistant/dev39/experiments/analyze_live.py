"""Audit both captures and all replays. Arrival order is evidence, not a future signal."""
import argparse
import json
from pathlib import Path

from eventlab.domain import HOT, excerpt
from eventlab.feeds import BOARD_SHA, board, parse_board
from eventlab.scoring import percentile
from .analyze_roles import check
from .record import cost
from .report_roles import read, verify_host
from .run_joint import recover
from .run_live import BUDGET, ORDERS, create, decode


def describe(row, events):
    check(not row["error"] and not row["run"]["invalid"] and row["peak_client"] == 1, "failed live run")
    run = recover(row, events, observer=create(row["arm"]))
    for a, c in zip(row["attempts"], run["calls"], strict=True):
        check(c["end"] >= c["start"] >= c["ready"] and a["end_ms"] >= a["start_ms"] >= a["ready"]
              and a.get("finish_reason") == "stop" and len(a["usage"]) == 2 and 0 < a["usage"][0] < 4096
              and all(type(v) is int and v >= 0 for v in a["usage"]), "clock or usage")
    requests = {e.seq: e for e in events if e.source == "chat"}
    answers = {}
    for item in run["chats"]:
        seq, = [s for s, e in requests.items() if item["at"] == e.at and e.value == item["question"]]
        check(seq not in answers, "duplicate answer")
        answers[seq] = item
    check(set(answers) == set(requests), "incomplete answers")
    q = answers[4]
    direct = [answers[i] for i in (1, 2, 3, 5, 6)]
    check(not q.get("route") and all(a["route"] == "state" for a in direct), "query route")
    receipts = run["calls"]
    digests = [c for c in receipts if c["kind"] == "digest"]
    busy = [c for c in receipts if c["start"] <= q["at"] < c["end"] and c["kind"] != "chat"]
    calls_during_reads = sum(any(c["start"] <= a["at"] < c["end"] for c in receipts) for a in direct)
    group = [e for e in events if e.source == "group"]
    preview_ok = None
    if row["arm"] == "B":
        check(not digests, "preview called the model")
        expected = [dict(key=e.key, seq=e.seq, issued=e.issued, quote=excerpt(e.value)) for e in group[-8:]]
        preview_ok = (len(run["digests"]) == 1 and run["digests"][0]["samples"] == expected
                      and run["digests"][0]["size"] == len(group)
                      and run["digests"][0]["omitted"] == max(0, len(group) - 8))
    first = {("gate", "集合地点为北门"): next(e.at for e in events if e.source == "organizer"),
             ("urgent", "@我 样机演示提前，请到场"): next(e.at for e in events if e.key == "urgent"),
             ("case", HOT): next(e.at for e in events if e.source == "probe" and e.seq == 3)}
    times, bad, qualified = {}, 0, 0
    for n in run["notifications"]:
        k = n["key"], n["text"]
        if k not in first or n["key"] in times or n["at"] < first[k]:
            bad += 1
        else:
            times[n["key"]] = n["at"] - first[k]
            qualified += n["text"] != n["display"]
    returns = [a["answer"] for a in direct]
    facts = [returns[0] == "集合地点为北门。", "@我 样机演示提前，请到场" in returns[1],
             "34.0" in returns[2] and HOT in returns[2], returns[3] == "集合地点为北门。",
             "没有有效的直接提及" in returns[4] and "铭牌" not in returns[4]]
    return dict(**cost(row["attempts"]), receipts_ms=times, missed=len(first)-len(times), unexpected=bad,
                qualified=qualified, late=sum(dt > 1500 for dt in times.values()), fact_evidence=facts,
                read_ms=[a["done"] for a in direct], reads_during_inference=calls_during_reads,
                exact=q["answer"].strip() == "53", answer=q["answer"], queue_ms=q["wait"],
                first_ms=q["first"], done_ms=q["done"], from_plan=q["done"] + q["at"] - requests[4].issued,
                busy=[c["kind"] for c in busy], peak_jobs=run["max_pending"],
                digest_ms=[c["end"] - c["start"] for c in digests], preview_ok=preview_ok,
                digests=len(run["digests"]), digest_tokens=sum(sum(c["usage"]) for c in digests))


def analyze(path):
    rows, sha = read(path)
    check([r["kind"] for r in rows] == ["host", "warmup"] + ["trial", "checkpoint"]*10 + ["complete"],
          "missing or extra run")
    host = rows[0]["host"]
    verify_host(host, 1, "llama3.1:8b")
    check(not rows[-1]["warnings"] and rows[-1]["runner_parallel"] == [1]
          and rows[0]["temperature"] == 0 and rows[0]["schema"] and rows[0]["max_tokens"] == 256, "conditions")
    points = [r for r in rows if r["kind"] == "checkpoint"]
    check(all(r["runner_parallel"] == [1] and r["resident"]["size"] == r["resident"]["size_vram"]
              and r["resident"] == points[0]["resident"] for r in points), "not resident")
    calls = [a for r in rows for a in r.get("attempts", [])]
    bill = cost(calls)
    check(not bill["failed"] and not bill["missing"] and bill["calls"] == rows[-1]["calls"] <= BUDGET
          and len(rows[1]["attempts"]) == 1 and calls[0]["finish_reason"] == "stop", "partial cost")
    runs = iter(r for r in rows if r["kind"] == "trial")
    sizes = {}
    for n, order in ORDERS.items():
        reports = []
        for i, arm in enumerate(order):
            row = next(runs)
            check(row["burst"] == n and row["arm"] == arm and row["capture"] == (i == 0), "unpaired method")
            if i == 0:
                events = decode(row["stamps"], n)
                ingress = row["ingress"]
                check(ingress["accepted"] == ingress["consumed"] == len(events) and not ingress["rejected"]
                      and ingress["complete"] and ingress["peak"] <= 256, "incomplete capture")
                image = row["image"]
                check(image["sha256"] == BOARD_SHA and image["returncode"] == 0
                      and parse_board(image["text"], spaced=True) == board(), "unverified screen image")
                delays = [e.at-e.issued for e in events if e.source != "screen"]
                source = dict(ingress=ingress, image_ms=next(e.at for e in events if e.source == "screen"),
                              other_lag_ms=[percentile(delays, .5), percentile(delays, .95), max(delays)],
                              stream_sha256=row["stream_sha256"])
            reports.append(dict(arm=arm, **describe(row, events)))
        effects = []
        for pair in (reports[1:3], reports[3:5]):
            a, b = sorted(pair, key=lambda x: x["arm"])
            effects.append(dict(delta_wait=a["queue_ms"] - b["queue_ms"], delta_done=a["done_ms"] - b["done_ms"],
                                delta_tokens=a["known"] - b["known"]))
        sizes[str(n)] = dict(source=source, capture=reports[0], matched=reports[1:], differences=effects)
    return dict(sha256=sha, total=bill, warmup=cost(rows[1]["attempts"]), sizes=sizes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--out", type=Path)
    group.add_argument("--check", type=Path)
    args = parser.parse_args()
    result = analyze(args.file)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2)
            f.write("\n")
    if args.check:
        check(json.loads(args.check.read_text(encoding="utf-8")) == result, "unexpected result")
    print(result["total"])
    for size, record in result["sizes"].items():
        print(size, record["source"])
        for r in [record["capture"], *record["matched"]]:
            print(*(r[k] for k in ("arm", "known", "busy", "queue_ms", "done_ms", "answer",
                                   "fact_evidence", "receipts_ms", "unexpected", "qualified", "preview_ok")))
        print(record["differences"])
