"""Read only the two sealed dev7 runs in the dev48 trial. No product or model imports."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
TRIAL = HERE.parents[1]
BENCH = TRIAL / "bench"
SCENES = ("quiet", "desk", "mixed", "rush")
METHODS = ("raw", "raw_batch", "rule_first", "focus")
PINS = ("4f764c3dcaef3cc087bead72d26ab9855f7011dc33dbdce57836e125992e7357",
        "870322bb1207590650c7491c3fdaab71caff9a139efe3823158ba614a448bfe4")
MS = 1_000_000


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read(path, pin):
    data = path.read_bytes()
    require(sha256(data).hexdigest() == pin, path.name)
    return data


def lines(data):
    return list(map(json.loads, data.splitlines()))


def source(e):
    if e["source"] == "inbox" and e["key"] in {"proof-a", "proof-b"}:
        return "proof_as_inbox"
    return e["source"]


def overlap(streams):
    seen = set()
    counts = {}
    for scene in SCENES:
        rows = [e for e in streams[scene] if e["source"] not in {"chat", "control"}]
        # Ignore only the replay delivery timestamp, never issue time, version or body.
        facts = {tuple(e[k] for k in ("source", "key", "seq", "issued", "value")) for e in rows}
        counts[scene] = dict(arrivals=len(rows), unique=len(facts), shared_with_earlier=len(facts & seen))
        require(seen <= facts, "samples no longer nested")
        seen |= facts
    return counts


def demo_matches(streams):
    # The bundled demo is separate from the benchmark. Match only the mapped values.
    keys = ("source", "key", "seq", "value")
    rows = []
    for idx, code in (("1", 23), ("2", 0)):
        path = TRIAL / "runs" / idx
        ctx = json.loads((path / "context.json").read_bytes())
        events = lines((path / "events.jsonl").read_bytes())
        require(ctx["machine"]["code"] == code and ctx["synthetic_probe"], "demo")
        for label in ("machine", "screen"):
            ref = ctx[label]
            same = lambda e: all(e[k] == ref[k] for k in keys)
            original, = [e for e in events if same(e)]
            bench_ms = []
            for scene in ("mixed", "rush"):
                item, = [e for e in streams[scene] if same(e)]
                bench_ms.append(item["at"])
            rows.append(dict(demo=idx, channel=label, key=ref["key"], demo_ms=original["at"],
                             bench_ms=bench_ms, code_or_ocr=code if label == "machine" else ctx["ocr"]))
    return rows


def raw_detail(attempts):
    tokens, context, calls = Counter(), Counter(), Counter()
    for a in attempts:
        job = a["job"]
        e, = job["events"]
        name = source(e)
        calls[name] += 1
        tokens[name] += sum(a["reply"]["usage"])
        if job["kind"] == "event":
            body = json.loads(job["messages"][1]["content"])["1"]
            require(body[:5] == [e["source"], 1, e["seq"], e["issued"], e["value"]], "event text")
            if len(body) == 6:
                key, = body[5]
                context[key] += 1
                if key == "前两次读数":
                    context["prior_values"] += len(body[5][key])
    return dict(calls=calls, tokens=tokens, context=context)


def questions(events, data):
    accepted = data["accepted_ns"]
    indices = [i for i, e in enumerate(events) if e["source"] == "chat"]
    terminal = data["terminal"]
    answers = [r for r in terminal if r["kind"] == "answer"]
    first, = [e["value"] for e in events[:indices[0]] if e["source"] == "inbox"]
    pushes = [r["done_ns"] for r in terminal if r["kind"] == "push" and r["text"] == first]
    require(len(pushes) <= 1 and answers[0]["text"].endswith("是「" + first + "」")
            and answers[1]["text"] == "已暂停所有提醒。" and answers[2]["text"] == str(17 * 6),
            "sample answers")
    position = ("absent" if not pushes else "before_question" if pushes[0] < accepted[indices[0]]
                else "after_answer" if pushes[0] > answers[0]["done_ns"] else "other")
    calls = data["attempts"]
    direct, = [a for a in calls if a["job"]["kind"] == "chat"]
    metrics = []
    for n, (i, answer) in enumerate(zip(indices, answers, strict=True)):
        start, end = accepted[i], answer["done_ns"]
        require(start <= end and (n == 2 or end < accepted[indices[n+1]]), "overlapping questions")
        active = [a for a in calls if a["job"]["kind"] == "event" and a["start_ns"] <= start < a["end_ns"]]
        metrics.append(dict(active_events=len(active), active_through_write=sum(end < a["end_ns"] for a in active),
                            after_plan_ms=(end-events[i]["at"]*MS)/MS, after_admission_ms=(end-start)/MS))
    metrics[2].update(to_call_ms=(direct["start_ns"] - accepted[indices[2]])/MS,
                      chat_tokens=sum(direct["reply"]["usage"]))
    return dict(first_push=position, questions=metrics)


def profile(slots, streams):
    path = BENCH / "evidence" / f"s{slots}"
    seal = json.loads(read(path / "seal.json", PINS[slots-1]))
    cfg = json.loads(read(path / "lock.json", seal["lock.json"]))
    require(cfg["slots"] == slots and cfg["format"] == "dev7-console-1", "profile")
    for name, digest in cfg["files"].items():
        read(BENCH / name, digest)
    # Only reuse the original pinned, standard-library validators, never measure.py.
    audit = runpy.run_path(str(BENCH / "audit_trials.py"))["audit"]
    witness = runpy.run_path(str(BENCH / "witness.py"))["check_trial"]
    rows = lines(read(path / "trials.jsonl", seal["trials.jsonl"]))
    require([r["spec"] for r in rows] == cfg["order"], "run order")
    arrivals, trials = defaultdict(list), defaultdict(dict)
    for n, r in enumerate(rows):
        s, d = r["spec"], r["data"]
        scene, method = s["scene"], s["method"]
        require(n == r["n"] and s["slots"] == slots and method not in trials[scene], "duplicate")
        raw = read(BENCH / "examples" / (scene + ".jsonl"), s["sha256"])
        events = lines(raw)
        require(events == streams[scene], "scene")
        count = audit(events, s, d)
        fname = f"terminal-{n:02d}.txt"
        seen = witness(events, d, read(path / fname, seal[fname]))
        arrivals[scene].append(d["accepted_ns"])
        lag = [t - e["at"] * MS for t, e in zip(d["accepted_ns"], events, strict=True)]
        info = questions(events, d)
        info.update(n=n, max_lag_ms=max(lag)/MS, event_calls=count["event_calls"], tokens=count["total"],
                    previews=seen["previews"], quoted=seen["quoted"], replays=seen["replays"])
        if method == "raw":
            info["by_source"] = raw_detail(d["attempts"])
        trials[scene][method] = info
    spread = {}
    for scene in SCENES:
        require(set(trials[scene]) == set(METHODS), "set of methods")
        gaps = [(max(g) - min(g))/MS for g in zip(*arrivals[scene], strict=True)]
        spread[scene] = dict(max_ms=max(gaps), line=gaps.index(max(gaps))+1)
    summary = {}
    for method in METHODS:
        records = [trials[s][method] for s in SCENES]
        local = [q for r in records for q in r["questions"][:2]]
        direct = [r["questions"][2] for r in records]
        summary[method] = dict(
            first_push=Counter(r["first_push"] for r in records),
            local_written_while_busy=sum(q["active_through_write"] > 0 for q in local),
            local_written_while_full=sum(q["active_through_write"] == slots for q in local),
            local_max_after_admission_ms=max(q["after_admission_ms"] for q in local),
            direct_arrived_full=sum(q["active_events"] == slots for q in direct),
            direct_to_call_ms=[q["to_call_ms"] for q in direct],
            direct_written_ms=[q["after_admission_ms"] for q in direct],
            direct_tokens=[q["chat_tokens"] for q in direct],
            quoted=sum(r["quoted"] for r in records), previews=sum(r["previews"] for r in records),
            total_tokens=sum(r["tokens"] for r in records))
    totals = {k: sum((trials[s]["raw"]["by_source"][k] for s in SCENES), Counter())
              for k in ("calls", "tokens", "context")}
    return dict(raw=totals, spread=spread, max_lag_ms=max(t["max_lag_ms"] for group in trials.values()
                for t in group.values()), methods=summary, trials=trials)


def main():
    streams = {s: lines((BENCH / "examples" / (s + ".jsonl")).read_bytes()) for s in SCENES}
    result = dict(version="dev7-console-1", new_model_calls=0, scenes=SCENES,
                  input={s: Counter(map(source, rows)) for s, rows in streams.items()},
                  overlap=overlap(streams), demo_value_matches=demo_matches(streams),
                  profiles={f"s{i}": profile(i, streams) for i in (1, 2)})
    text = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    filename = HERE / "result.json"
    if sys.argv[1:] == ["--save"]:
        with filename.open("xb") as f:
            f.write(text.encode())
    elif sys.argv[1:] == ["--check"]:
        require(filename.read_bytes() == text.encode(), "result changed")
        print("OK: 2 sealed profiles, 32 trials, 96 answers. No new inference.")
    elif not sys.argv[1:]:
        print(text, end="")
    else:
        raise SystemExit("audit.py [--save|--check]")


if __name__ == "__main__":
    main()
