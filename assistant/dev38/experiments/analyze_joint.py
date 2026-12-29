"""Reconstruct the joint public comparison without any model or GPU."""
import argparse
import json
from pathlib import Path

from eventlab.cli import fingerprint
from eventlab.feeds import SCENES, stream
from eventlab.scoring import measure, percentile
from .analyze_roles import check
from .record import cost
from .run_joint import BUDGET, METHODS, order, recover


def audit(row):
    run, attempts = row["run"], row["attempts"]
    method = run["method"]
    check(row["stream_sha256"] == fingerprint(stream(row["scene"])), "input mismatch")
    recover(row, stream(row["scene"]))
    check(run["slots"] == 1 and run["window"] == 400 and run["mode"] == "realtime"
          and row["peak_client"] <= 1 and not row["error"], "conditions or request failure")
    check(len(run["calls"]) == len(attempts), "attempt count")
    for c, a in zip(run["calls"], attempts):
        check(not a.get("error") and a["usage"] and len(a["usage"]) == 2 and 0 < a["usage"][0] < 4096
              and all(type(x) is int and x >= 0 for x in a["usage"]) and a["finish_reason"] is not None,
              "unmetered call")
        check(all(c[k] == a[k] for k in ("kind", "usage", "ready", "finish_reason"))
              and c["end"] >= c["start"] >= c["ready"] and a["end_ms"] >= a["start_ms"] >= a["ready"],
              "out of order or attributed to another request")
        if a["kind"] == "event":
            check(method not in ("rule_first", "rule_per_item"), "unplanned event call")
            if method in ("delta", "wait_each"):
                check(c["cards"] == 1, "missing card or accidental batching")
    for q in run["chats"]:
        check(not q.get("route") and any(c["kind"] == "chat" and c["ready"] == q["at"] and
              c["end"] - c["ready"] == q["done"] for c in run["calls"]), "chat time or route")
    m = measure(run, row["scene"])
    check(m["total_tokens"] == cost(attempts)["known"], "token disagreement")
    return m


def stats(group):
    by_scene = {r["scene"]: audit(r) for r in group}
    calls = [a for row in group for a in row["attempts"]]
    chats = [c for row in group for c in row["run"]["chats"]]
    ages = [age for m in by_scene.values() for age in m["latencies"]]
    def tails(values):
        return [len(values), percentile(values, .5), percentile(values, .95)]
    counts = {k: sum(m[k] for m in by_scene.values()) for k in (
        "timely", "timely_fresh", "timely_qualified", "expected", "bad", "optional", "missed",
        "late", "invalid", "empty_event_calls", "chat_count", "substituted")}
    amounts = {kind: cost([a for a in calls if a["kind"] == kind])["known"] for kind in ("event", "chat", "digest")}
    empty = sum(sum(c["usage"]) for row in group for c in row["run"]["calls"]
                if c["kind"] == "event" and c["cards"] == 0)
    return dict(**counts, **cost(calls), by_kind=amounts, empty_tokens=empty,
                peak_waiting_jobs=max(t["run"]["max_pending"] for t in group),
                peak_requests=max(t["peak_client"] for t in group),
                alert_ms=tails(ages), first_ms=tails([c["first"] for c in chats if c["first"] is not None]),
                chat_ms=tails([c["done"] for c in chats]),
                scenes={s: [v["total_tokens"], v["timely_fresh"], v["missed"], v["invalid"]]
                        for s, v in by_scene.items()})


def summarize(path):
    raw = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
    header = raw[0]
    check(header["kind"] == "host" and raw[-1]["kind"] == "complete" and not raw[-1]["warnings"],
          "incomplete joint measurement")
    check(header["host"]["model"] == "llama3.1:8b" and header["host"]["slots"] == 1
          and header["temperature"] == 0 and header["schema"] and not header["host"]["cloud"]
          and raw[2]["runner_parallel"] == raw[-1]["runner_parallel"] == [1], "host mismatch")
    checkpoints = [t for t in raw if t["kind"] == "checkpoint"]
    check([(r["repeat"], r["scene"]) for r in checkpoints] == [(i, s) for i in (0, 1) for s in SCENES]
          and all(t["resident"] == raw[2]["resident"] for t in checkpoints)
          and raw[2]["resident"]["size"] == raw[2]["resident"]["size_vram"], "residency gap")
    trials = [r for r in raw if r["kind"] == "trial"]
    check([(r["repeat"], r["scene"], r["run"]["method"]) for r in trials] ==
          [(repeat, s, m) for repeat in range(2) for i, s in enumerate(SCENES) for m in order(i, repeat)],
          "missing or unpaired trial")
    overall = cost([a for t in raw for a in t.get("attempts", [])])
    check(overall["calls"] == raw[-1]["calls"] <= BUDGET and not overall["missing"]
          and raw[1]["kind"] == "warmup" and len(raw[1]["attempts"]) == 1, "unaccounted requests")
    rounds = []
    for rep in (0, 1):
        result = {m: stats([t for t in trials if t["repeat"] == rep and t["run"]["method"] == m])
                  for m in METHODS}
        for m, v in result.items():
            for name in ("direct", "delta"):
                base = result[name]
                eligible = not (v["invalid"] or base["invalid"] or not base["known"])
                v["saving_vs_" + name] = round(1 - v["known"] / base["known"], 6) if eligible else None
                v["counts_not_worse_vs_" + name] = (
                    v["timely_fresh"] >= base["timely_fresh"]
                    and all(v[k] <= base[k] for k in ("missed", "bad", "optional", "invalid")))
        diff = {s: [result[left]["scenes"][s][0] - result[right]["scenes"][s][0]
                    for left, right in (("delta", "wait_each"), ("wait_each", "hybrid"))] for s in SCENES}
        rounds.append(dict(policies=result, wait_then_merge_token_deltas=diff))
    return dict(total=overall, warmup=cost(raw[1]["attempts"]), rounds=rounds)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("raw", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    stats_all = summarize(args.raw)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(stats_all, f, sort_keys=True, indent=2)
            f.write("\n")
    print(stats_all["total"])
    for i, group in enumerate(stats_all["rounds"]):
        for name, v in group["policies"].items():
            print(i + 1, name, *(v[k] for k in ("calls", "known", "timely_fresh", "missed", "bad",
                  "optional", "invalid", "saving_vs_direct", "saving_vs_delta")))
        print({k: v for k, v in group["wait_then_merge_token_deltas"].items() if any(v)})
