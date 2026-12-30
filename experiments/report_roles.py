"""Read-only verification for the frozen transfer experiment. Export no texts, profiles or positions."""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path

from eventlab.cli import fingerprint
from eventlab.feeds import stream
from eventlab.triage import METHODS, PROTOCOLS, admitted
from .analyze_roles import analyze, check, section, targets
from .corpus import data, inputs
from .legacy_check import LEGACY, role_events
from .record import cost
from .run_roles import order

OBSERVATIONS = "ad0b69b3b7b7d0abc6d6ec8e836d1b4e358a3225a068b27dd136cc7f9336a362"
ANSWERS = "0b8c6eac5bbba99d2caaf33d10503e658e134a806dd589de5e4acb2395d9a445"
MODELS = {"8b": "llama3.1:8b", "3b": "llama3.2:latest"}


def read(path):
    raw = path.read_bytes()
    return [json.loads(line) for line in raw.splitlines()], hashlib.sha256(raw).hexdigest()


def verify_host(host, slots, name):
    check(host["model"] == name and host["device"] == "cuda" and host["context"] == 4096
          and host["slots"] == slots and not host["cloud"] and host["quantization"] == "Q4_K_M",
          "unexpected inference conditions")


def independent(rows, truth, stats, gap):
    """Recount from one-based answer numbers, delivery records and receipts only."""
    tp = fp = fn = on_time = paired = tokens = 0
    delivered = {}
    ages = []
    for t in rows:
        case = t["case"]
        expected = truth[case // 2][case % 2]["need"]
        delivered[case] = set()
        for n in t["alerts"]:
            i = int(n["key"].split("-")[1]) + 1
            check(i not in delivered[case], "duplicate notification")
            delivered[case].add(i)
            if i in expected:
                tp += 1
                age = n["at"] - (i - 1) * gap
                ages.append(age)
                on_time += age <= 1500
            else:
                fp += 1
        fn += sum(i not in delivered[case] for i in expected)
        tokens += sum(sum(c["usage"] or ()) for c in t["receipts"])
    for j, pair in enumerate(truth):
        for role in (0, 1):
            for i in pair[role]["need"]:
                if i not in pair[1-role]["need"]:
                    paired += i in delivered[2*j+role] and i not in delivered[2*j+1-role]
    check((tp, fp, fn, on_time, paired, tokens) ==
          tuple(stats[k] for k in ("tp", "fp", "fn", "timely", "correct_both", "known")), "counts disagree")
    p95 = sorted(ages)[math.ceil(len(ages) * .95) - 1] if ages else None
    check(p95 == stats["alert_ms"]["p95"], "tail disagrees")


def summarize_round(rows, streams, lookup, labels, gap, policies=(*METHODS, "idle")):
    summary = {}
    for policy in policies:
        trials = [dict(r, repeat=0) for r in rows if r["policy"] == policy]
        v = section(trials, streams, lookup, 1, gap)
        v.pop("missed_positions")
        v.pop("false_positions")
        if policy != "idle":
            independent(trials, labels, v, gap)
            base = summary.get("each", v)
            eligible = v["valid_for_ratio"] and base["valid_for_ratio"] and base["known"]
            v["saving"] = round(1 - v["known"] / base["known"], 5) if eligible else None
            v["no_count_regression"] = (v["fn"] <= base["fn"] and v["fp"] <= base["fp"]
                                         and v["timely"] >= base["timely"])
            v["meets_joint_check"] = bool(eligible and v["known"] * 5 <= base["known"]
                                           and v["no_count_regression"])
        summary[policy] = v
    return summary


def legacy(path, streams, labels, lookup):
    raw, digest = read(path)
    check(raw[0]["input_sha256"] == OBSERVATIONS and raw[-1]["kind"] == "complete"
          and raw[-1]["runner_parallel"] == [1] and not raw[-1]["warnings"], "legacy run incomplete")
    verify_host(raw[0]["host"], 1, MODELS["8b"])
    trials = [r for r in raw if r["kind"] in ("roles", "flood")]
    pairs = [(i, m) for i in range(len(lookup)) for m in LEGACY]
    pairs.extend((n, m) for n in (8, 5000) for m in ("hybrid", "rule_first"))
    check(Counter((t["case"], t["policy"]) for t in trials) == Counter(pairs), "bad legacy grid")
    for row in trials:
        i = row["case"]
        events = (role_events(streams[i // 2], i % 2) if row["kind"] == "roles"
                  else stream("flood", burst=i, duplicate=0))
        check(fingerprint(events) == row["input_hash"] and row["peak_client"] == 1, "legacy inputs changed")
        check(not row["invalid"] and all(a.get("usage") and a["finish_reason"] == "stop"
              and not a.get("error") for a in row["attempts"]), "legacy invalid or missing usage")
        check(Counter((a["kind"], a["ready"], tuple(a["usage"])) for a in row["attempts"]) ==
              Counter((a["kind"], a["ready"], tuple(a["usage"])) for a in row["receipts"]), "legacy billing")
        if row["kind"] == "roles":
            check(len(row["chats"]) == 2 and len(row["digests"]) == 1, "legacy coverage")
            offered = {"group/" + e.key: e for e in events if e.source == "group"}
            for n in row["alerts"]:
                e = offered[n["key"]]
                check(n["display"] == e.value == n["text"] and n["at"] >= e.at, "legacy content")
    result = {}
    for m in LEGACY:
        selected = [t for t in trials if t["policy"] == m and t["kind"] == "roles"]
        # Legacy has no counter of unstarted messages. Never report a fabricated zero for it.
        rows = [dict(t, repeat=0, excluded=[], unstarted_peak=0) for t in selected]
        v = section(rows, streams, lookup, 1, 30)
        independent(rows, labels, v, 30)
        for key in ("excluded", "lost_before_review", "missed_positions", "false_positions", "peak_unstarted"):
            v.pop(key)
        v["digests"] = sum(len(t["digests"]) for t in selected)
        result[m] = v
    flood = [dict(size=t["case"], policy=t["policy"], alerts=len(t["alerts"]),
                  chats=len(t["chats"]), quotes=sum("@我 样机演示提前，请到场" in c["answer"] for c in t["chats"]),
                  **cost(t["attempts"])) for t in trials if t["kind"] == "flood"]
    return dict(sha256=digest, host_sha256=raw[0]["host"]["sha256"], policies=result, flood=flood,
                all_calls=cost([a for r in raw for a in r.get("attempts", [])]))


def build(root):
    obs, truth = root / "inputs.json", root / "truth.json"
    streams, digest = inputs(obs)
    labels, key = data(truth)
    check(digest == OBSERVATIONS and key == ANSWERS, "frozen corpus changed")
    lookup = [s for stream_, pair in zip(streams, labels) for s in targets(stream_["messages"], pair)]
    blocks, models, variants, slices = {}, {}, Counter(), Counter()
    for i, need in enumerate(lookup):
        s = streams[i // 2]
        for j in need:
            text = s["messages"][j]
            cat = "prefix" if text.startswith("@我 ") else "inside" if "@我 " in text else "role"
            slices[cat] += 1
            slices[cat + "_admitted"] += int(admitted(text, s["profiles"][i % 2]))
    bills = []
    for model, name in MODELS.items():
        for slots in (1, 2):
            for protocol in PROTOCOLS:
                tag = f"{model}-s{slots}-{protocol}"
                path = root / "runs-d3574fd" / (tag + ".jsonl")
                raw, sha = read(path)
                stats = analyze(path, obs, truth)
                info = stats["host"]
                verify_host(info, slots, name)
                check(models.setdefault(model, info["sha256"]) == info["sha256"], "model changed")
                n = 2 if model == "8b" and slots == 1 else 1
                check(stats["rounds"] == n and stats["gap"] == 30 and stats["protocol"] == protocol
                      and raw[0]["max_tokens"] == 256, "wrong comparison")
                check(raw[2]["runner_parallel"] == raw[-1]["runner_parallel"] == [slots], "slot mismatch")
                check(raw[1]["attempts"][0]["finish_reason"] == "stop" and not stats["warmup"]["missing"],
                      "warmup incomplete")
                points = [r for r in raw if r["kind"] == "checkpoint"]
                check([(r["repeat"], r["case"]) for r in points] ==
                      [(r, i) for r in range(n) for i in range(len(lookup))], "missing checkpoint")
                check(all(t["resident"] == raw[2]["resident"] for t in points)
                      and raw[2]["resident"]["size"] == raw[2]["resident"]["size_vram"], "residency")
                trials = [t for t in raw if t["kind"] == "trial"]
                rounds = []
                for r in range(n):
                    rows = [t for t in trials if t["repeat"] == r]
                    check([(t["case"], t["policy"]) for t in rows] == [(0, "idle")] +
                          [(i, p) for i in range(len(lookup)) for p in order(r, i)], "order changed")
                    rounds.append(summarize_round(rows, streams, lookup, labels, 30))
                variants.update(hashlib.sha256(c["answer"].encode()).hexdigest()
                                for t in trials for c in t["chats"])
                bills += [a for t in raw for a in t.get("attempts", [])]
                resources = {k: [min(x[k] for x in stats["resources"]), max(x[k] for x in stats["resources"])]
                             for k in ("free_mib", "temp_c", "ollama_rss_mib", "available_mib", "ollama_cpu_s")}
                blocks[tag] = dict(sha256=sha, calls=raw[-1]["calls"], elapsed_s=stats["elapsed_s"],
                                   version=info["version"], device=info["before"]["gpu"],
                                   residency=raw[2]["resident"], checkpoints=len(points), minmax=resources,
                                   warmup=stats["warmup"], rounds=rounds)
    check(len(bills) <= 4000, "over budget")
    prior = legacy(root / "legacy-8b.jsonl", streams, labels, lookup)
    check(prior["host_sha256"] == models["8b"], "legacy used different weights")
    return dict(inputs=digest, answers=key, models=models, primary=cost(bills), variants=variants,
                rule_once=stats["rule_once"], mention_slices=slices, blocks=blocks, legacy=prior)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    dest = parser.add_mutually_exclusive_group()
    dest.add_argument("--out", type=Path)
    dest.add_argument("--check", type=Path)
    args = parser.parse_args()
    report = build(args.root)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, sort_keys=True, ensure_ascii=False, allow_nan=False)
            f.write("\n")
    if args.check:
        check(json.loads(args.check.read_text(encoding="utf-8")) == report, "stored results differ")
    print("primary", report["primary"])
    print("gate", report["mention_slices"])
    for key, block in report["blocks"].items():
        for i, policies in enumerate(block["rounds"], 1):
            for m in METHODS:
                v = policies[m]
                print(key, i, m, *(v[k] for k in ("tp", "fp", "fn", "timely", "correct_both", "known",
                                                 "saving", "meets_joint_check")))
