"""Compare real 8B wait_each with the frozen 05 r2 delta/hybrid runs."""
import argparse
import json
from pathlib import Path

from eventlab.cli import fingerprint
from eventlab.feeds import stream
from eventlab.scoring import measure, percentile

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "2026-12-25-local-model/data/matrix-llama31-8b-r2.jsonl"
WE = HERE / "data/wait-each-llama31-8b-r1.jsonl"
SCENES = ("change", "day", "rumour", "late", "withdraw", "quiet", "recovery",
          "two", "reopen", "flood", "dense", "race")


def read(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]


def totals(rows, method):
    chosen = [r for r in rows if r["method"] == method]
    if sorted(r["scene"] for r in chosen) != sorted(SCENES):
        raise ValueError("expected all twelve scenes exactly once")
    for row in chosen:
        if row.get("status") != "ok" or row["stream_sha256"] != fingerprint(stream(row["scene"])):
            raise ValueError("incomplete trial or changed inputs")
        run = row["run"]
        if (row["model"] != "llama3.1:8b" or run["method"] != method or run["mode"] != "realtime"
                or run["slots"] != 1 or run["window"] != 400):
            raise ValueError("unexpected historical conditions")
        attempts = row["raw_model_calls"]
        if len(attempts) != len(run["calls"]):
            raise ValueError("missing call evidence")
        for a, c in zip(attempts, run["calls"]):
            if (a.get("error") or not a.get("usage") or len(a["usage"]) != 2
                    or not all(type(x) is int and x >= 0 for x in a["usage"]) or a["usage"][0] < 1
                    or any(a.get(k) != c.get(k) for k in ("kind", "ready", "usage"))):
                raise ValueError("missing or inconsistent usage")
    ms = [measure(r["run"], r["scene"]) for r in chosen]
    for row, m in zip(chosen, ms):
        if any(row["metrics"][k] != m[k] for k in (
                "requests", "total_tokens", "timely", "timely_fresh", "missed", "invalid", "bad", "optional")):
            raise ValueError("stored score disagrees with receipts")
    return {
        "valid_for_ratio": all(not m["invalid"] and not m["missing_usage"] for m in ms),
        "calls": sum(m["requests"] for m in ms), "tokens": sum(m["total_tokens"] for m in ms),
        "timely": sum(m["timely"] for m in ms), "timely_fresh": sum(m["timely_fresh"] for m in ms),
        "late": sum(m["late"] for m in ms), "missed": sum(m["missed"] for m in ms),
        "invalid": sum(m["invalid"] for m in ms), "bad": sum(m["bad"] for m in ms),
        "optional": sum(m["optional"] for m in ms),
    }


def latency(rows):
    alerts, first, done = [], [], []
    for row in rows:
        m = measure(row["run"], row["scene"])
        alerts.extend(m["latencies"])
        for chat in row["run"]["chats"]:
            if chat["first"] is not None:
                first.append(chat["first"])
            done.append(chat["done"])
    return {"alerts_n": len(alerts), "alert_p50": percentile(alerts, .5),
            "alert_p95": percentile(alerts, .95),
            "chat_n": len(first), "chat_first_p50": percentile(first, .5),
            "chat_first_p95": percentile(first, .95),
            "chat_done_p50": percentile(done, .5), "chat_done_p95": percentile(done, .95)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, help="write JSON to a new path; existing is refused")
    args = ap.parse_args()
    base = read(BASE)
    we = read(WE)
    if {r["repeat"] for r in we} != {0, 1} or {r["repeat"] for r in base} != {0}:
        raise ValueError("expected two wait rounds against one frozen reference")
    if len(we) != 2 * len(SCENES) or any(t["method"] != "wait_each" for t in we):
        raise ValueError("unexpected wait grid")
    rounds = []
    for rep in sorted({r["repeat"] for r in we}):
        wr = [r for r in we if r["repeat"] == rep]
        d = totals(base, "delta")
        h = totals(base, "hybrid")
        w = totals(wr, "wait_each")
        dl = latency([r for r in base if r["method"] == "delta"])
        hl = latency([r for r in base if r["method"] == "hybrid"])
        wl = latency(wr)
        per = []
        for scene in SCENES:
            bd = next(r for r in base if r["scene"] == scene and r["method"] == "delta")["metrics"]
            bh = next(r for r in base if r["scene"] == scene and r["method"] == "hybrid")["metrics"]
            bw = next(r for r in wr if r["scene"] == scene)["metrics"]
            per.append({"scene": scene, "delta_tokens": bd["total_tokens"],
                        "hybrid_tokens": bh["total_tokens"], "wait_each_tokens": bw["total_tokens"],
                        "delta_fresh": bd["timely_fresh"], "hybrid_fresh": bh["timely_fresh"],
                        "wait_each_fresh": bw["timely_fresh"], "wait_each_missed": bw["missed"]})
        wait_only = sum(p["delta_tokens"] - p["wait_each_tokens"] for p in per
                        if p["delta_tokens"] > p["wait_each_tokens"] == p["hybrid_tokens"])
        merge = sum(p["wait_each_tokens"] - p["hybrid_tokens"] for p in per
                    if p["delta_tokens"] == p["wait_each_tokens"] > p["hybrid_tokens"])
        rounds.append({"repeat": rep, "delta": d, "hybrid": h, "wait_each": w,
                       "delta_latency_ms": dl, "hybrid_latency_ms": hl, "wait_each_latency_ms": wl,
                       "delta_minus_hybrid": d["tokens"] - h["tokens"],
                       "delta_minus_wait_each": d["tokens"] - w["tokens"],
                       "wait_only_saving": wait_only, "merged_saving": merge,
                       "per_scene": per})
    stable = all(json.dumps(r["wait_each"], sort_keys=True) == json.dumps(rounds[0]["wait_each"], sort_keys=True)
                 for r in rounds)
    out = {"input": WE.relative_to(HERE.parent.parent).as_posix(),
           "base": BASE.relative_to(HERE.parent.parent).as_posix(), "rounds": rounds,
           "same_wait_each_aggregate_both_rounds": stable, "baseline_reused": True,
           "verified_ratio": None,
           "scope": "Historical counts only. One shared reference. No controlled, paired saving claim."}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if args.out:
        with args.out.open("x", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
            f.write("\n")


if __name__ == "__main__":
    main()
