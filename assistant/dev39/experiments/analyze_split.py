"""A full ledger for the equal-content B/C comparison and the changed A/B grouping."""
import argparse
from pathlib import Path
import json

from .analyze_guard import distribution as dist
from .analyze_mixed import laws, evaluate, summarize
from .analyze_roles import check
from .record import cost
from .report_roles import read, verify_host
from .run_joint import recover
from .run_mixed import prepare, SOURCE
from .split import Split, LIMITS, schedule, OFFSETS

ROOT = Path(__file__).resolve().parents[1]


def inspect(row, events, role, wanted):
    engine = Split(row["arm"], role, row["split"])
    group = [e for e in events if e.source == "group"]
    public = row["dataset"] == "example"
    if public:
        wanted = {i for i in wanted if i < 8}
        run = recover(row, events, observer=engine)
        q, = run["chats"]
        check(q["at"] == events[-1].at and not q["substituted"] and not q.get("route")
              and not run["excluded"] and not run["dropped"], "bad public workload")
        index = {"group/"+e.key: i for i, e in enumerate(group)}
        chosen = {}
        for n in run["notifications"]:
            i = index[n["key"]]
            check(i not in chosen and n["display"] == n["text"] == group[i].value and n["at"] >= group[i].at,
                  "wrong alert attribution")
            chosen[i] = n["at"] - group[i].at
        data = dict(chosen=chosen, need=wanted)
    else:
        data = evaluate(row, events, role, wanted, subject=engine)
        run = row["run"]
    check(not engine.unstarted and not row["error"] and row["peak_client"] == 1 and not run["invalid"],
          "invalid run")
    attempts = row["attempts"]
    requests, questions = [], []
    previous = -1
    for a, c in zip(attempts, run["calls"], strict=True):
        check(a["key_format"] == "local-v1" and a["start_ms"] >= previous and a["finish_reason"] == "stop"
              and not a.get("error") and a["usage"] and len(a["usage"]) == 2
              and all(type(n) is int and n >= 0 for n in a["usage"]) and 0 < a["usage"][0] < 4096,
              "not a complete single-slot request")
        previous = a["end_ms"]
        if c["kind"] == "chat":
            questions.append(a["input_sha256"])
        else:
            requests.append((a, c))
    width = 8 if row["split"] == "A" else 4
    release = 4 if row["split"] == "C" else 8
    check(len(requests)*width == len(group) and len(questions) == (1 if public else 2), "wrong grouping")
    for i, (a, c) in enumerate(requests):
        lo = i*width
        milestone = (lo//release+1)*release-1
        check(a["keys"] == [e.key for e in group[lo:lo+width]] and c["cards"] == width
              and a["ready"] == group[milestone].at, "wrong chunk or release")
    qc = [q for q in run["chats"] if not q.get("route")]
    check(all(0 <= q["wait"] <= q["first"] <= q["done"] + 1 and not q["substituted"] for q in qc),
          "prompt/time mismatch")
    return dict(chosen=data["chosen"], need=data["need"], bill=cost(attempts), wait=[q["wait"] for q in qc],
                done=[q["done"] for q in qc], exact=[q["answer"].strip() == t
                for q, t in zip(qc, ["49"] if public else ["49", "53"], strict=True)],
                questions=questions, signatures=[(a["input_sha256"], a["schema_sha256"]) for a, _ in requests],
                service=[c["end"]-c["start"] for _, c in requests],
                tail=requests[-1][1]["end"] - group[-1].at, data=data)


def pool(rows):
    t = sum(len(x["need"]) for x in rows)
    correct = [dt for x in rows for i, dt in x["chosen"].items() if i in x["need"]]
    return dict(n=len(rows), tp=len(correct), fn=t-len(correct), positives=t, correct=dist(correct),
                fp=sum(len(x["chosen"].keys()-x["need"]) for x in rows),
                timely=sum(dt <= 1500 for dt in correct), exact=sum(sum(x["exact"]) for x in rows),
                tail=dist([x["tail"] for x in rows]),
                **{k: dist([a for x in rows for a in x[k]]) for k in ("service", "wait", "done")},
                bill={k: sum(r["bill"][k] for r in rows) for k in rows[0]["bill"]})


def delta(left, right):
    d = dict(faster=0, slower=0, gained=0, lost=0, new_fp=0, removed_fp=0, gained_timely=0, lost_timely=0)
    times = []
    for a, b in zip(left, right, strict=True):
        check(a["need"] == b["need"] and a["questions"] == b["questions"], "unpaired role/task")
        xs, ys, targets = a["chosen"], b["chosen"], a["need"]
        added, lost = ys.keys() - xs.keys(), xs.keys() - ys.keys()
        d["gained"] += len(added & targets)
        d["lost"] += len(lost & targets)
        d["new_fp"] += len(added - targets)
        d["removed_fp"] += len(lost - targets)
        good, now = ({i for i, dt in s.items() if i in targets and dt <= 1500} for s in (xs, ys))
        d["gained_timely"] += len(now-good)
        d["lost_timely"] += len(good-now)
        times.extend(y-x for x, y in zip(a["done"], b["done"], strict=True))
    return dict(d, faster=sum(n < 0 for n in times), slower=sum(n > 0 for n in times), elapsed_delta=dist(times))


def report(dataset, rows):
    ordered = {m: [rows[i][m] for i in sorted(rows)] for m in "ABC"}
    check(all(b["signatures"] == c["signatures"] for b, c in zip(ordered["B"], ordered["C"], strict=True)),
          "early release changed the prompts")
    compare = {a+b: delta(ordered[a], ordered[b]) for a, b in ("AB", "BC", "AC")}
    results = {k: pool(items) for k, items in ordered.items()}
    if dataset == "example":
        phases = {str(t): {k: pool([r for i, r in enumerate(items) if (i//2)%len(OFFSETS) == idx])
                           for k, items in ordered.items()} for idx, t in enumerate(OFFSETS)}
        return dict(methods=results, compare=compare, phases=phases)
    for k, items in ordered.items():
        m = summarize([r["data"] for r in items])
        g = m["group"]
        check(m["total"] == results[k]["bill"] and g["in_time"] == results[k]["timely"] and
              all(g[f] == results[k][f] for f in ("tp", "fp", "fn")), "independent count mismatch")
        results[k].update(both=g["both"], contrasts=g["contrasts"], fresh=m["timing"]["fresh_in_time"],
                          wrong=m["timing"]["wrong"], missing=m["timing"]["missing"],
                          facts=m["user"]["facts"], pending=m["max_pending"])
    return dict(methods=results, compare=compare)


def analyze(path, root=ROOT):
    rows, sha = read(path)
    h, end = rows[0], rows[-1]
    verify_host(h["host"], 1, "llama3.1:8b")
    mode = h["mode"]
    data = prepare(mode, root)
    truth = laws(root, data)
    tasks = list(schedule(data))
    check(h["inputs"] == {k: SOURCE[k][1] for k in data} and h["protocol"] == "split"
          and h["schema"] and h["temperature"] == 0 and h["max_tokens"] == 256
          and end["runner_parallel"] == [1] and not end["warnings"], "conditions")
    check([r["kind"] for r in rows] == ["host", "warmup"] + ["sample", "trial"]*len(tasks) + ["complete"],
          "partial run")
    bill = cost([a for r in rows for a in r.get("attempts", [])])
    check(not bill["failed"] and not bill["missing"] and bill["calls"] == end["calls"] == LIMITS[mode]
          and len(rows[1]["attempts"]) == 1 and rows[1]["attempts"][0]["finish_reason"] == "stop",
          "unaccounted requests")
    results = {d: {} for d in data}
    samples = rows[2:-1:2]
    for (d, i, arm, role, events, method), point, row in zip(tasks, samples, rows[3:-1:2], strict=True):
        check(all((r["dataset"], r["case"], r["arm"], r["split"]) == (d, i, arm, method) for r in (point, row)),
              "different case")
        check(point["valid"] and point["runner_parallel"] == [1] and point["resident"] == samples[0]["resident"]
              and point["resident"]["size"] == point["resident"]["size_vram"], "resource stop")
        needed = truth[d][i%2 if d == "example" else i]
        results[d].setdefault(i, {})[method] = inspect(row, events, role, needed)
    return dict(sha256=sha, mode=mode, total=bill, warmup=cost(rows[1]["attempts"]), inputs=h["inputs"],
                model=h["host"]["sha256"], elapsed=end["elapsed"],
                max_temp=max(x["sample"]["temp_c"] for x in samples),
                min_ram=min(x["sample"]["available_mib"] for x in samples),
                datasets={d: report(d, r) for d, r in results.items()})


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--check", type=Path)
    group.add_argument("--out", type=Path)
    args = p.parse_args()
    result = analyze(args.source)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True)
            f.write("\n")
    if args.check:
        check(result == json.loads(args.check.read_bytes()), "different split summary")
    print(result["total"])
    print("set mode calls tokens tp fp fn timely wait95 done95 tail95")
    for name, data in result["datasets"].items():
        for method, row in data["methods"].items():
            print(name, method, row["bill"]["calls"], row["bill"]["known"],
                  *(row[k] for k in ("tp", "fp", "fn", "timely")), *(row[k]["p95"] for k in ("wait", "done", "tail")))
