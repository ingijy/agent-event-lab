"""Reconstruct the continuous session and check observations against planned opportunities."""
import argparse
from bisect import bisect_right
import json
from pathlib import Path
import re

from eventlab.attention import AttentionEngine
from eventlab.cli import fingerprint
from eventlab.domain import HOT
from .analyze_guard import distribution
from .analyze_roles import check
from .endurance import CounterSink
from .record import cost
from .report_roles import read, verify_host
from .run_continuous import INTERVAL, NAME, PERIOD, counts, ordered, plan
from .run_guard import unpack
from .run_joint import clock_bounds, recover


class Observer(AttentionEngine):
    """Check the exact replay prefix from which each resource sample took its view."""
    def __init__(self, trial, samples, events):
        super().__init__()
        self.out["log"] = CounterSink()
        self.flush_ids = (i for i, action in enumerate(trial["timeline"]) if action[0] == "flush")
        self.checkpoints = {}
        times = [e.at for e in events]
        prev_t = prev_i = -1
        for s in samples:
            snap = s["snapshot"]
            status = s["ingress"]
            i, t = snap["index"], s["local_ms"]
            check(type(i) is type(t) is int and prev_i < i < len(trial["timeline"]) and prev_t < t
                  and snap["at"] <= t <= trial["elapsed_ms"], "out-of-order checkpoint")
            action = trial["timeline"][i]
            check(action[:2] == ["flush", snap["at"]], "snapshot is not a publication boundary")
            check(action[2] <= status["consumed"] <= status["accepted"] <= bisect_right(times, t)
                  and not status["rejected"] and not status["complete"]
                  and status["accepted"]-status["consumed"] <= status["peak"] <= trial["ingress"]["peak"],
                  "inconsistent intake prefix")
            self.checkpoints[i] = snap
            prev_t, prev_i = t, i

    def flush(self, at):
        super().flush(at)
        i = next(self.flush_ids)
        if i in self.checkpoints:
            check(self.checkpoints.pop(i) == dict(at=at, index=i, **counts(self)), "state at checkpoint changed")


def resources(samples, elapsed):
    check(len(samples) >= 3 and "snapshot" not in samples[0] and "snapshot" not in samples[-1],
          "missing head or tail checkpoint")
    series = [s["sample"] for s in samples]
    resident = samples[0]["resident"]
    check(resident["size_vram"] == resident["size"] > 0 and resident["context_length"] == 4096,
          "GPU residency not established")
    check(all(s["valid"] and s["runner_parallel"] == [1] and s["resident"] == resident for s in samples)
          and all(not x["on_battery"] and 0 < x["temp_c"] < 83 and x["available_mib"] >= 1500
                  and x["free_mib"] >= 2500 for x in series), "operating limit")
    delta = [b["wall_s"]-a["wall_s"] for a, b in zip(samples, samples[1:])]
    check(0 <= samples[0]["wall_s"] <= samples[-1]["wall_s"] <= elapsed
          and all(0 <= d <= INTERVAL + 5 for d in delta), "checkpoint gap")
    result = dict(samples=len(samples), max_gap_s=round(max(delta), 3), gpu_bytes=resident["size_vram"])
    for key in ("available_mib", "free_mib", "temp_c", "client_cpu_s", "ollama_cpu_s",
                "client_rss_mib", "ollama_rss_mib", "load_pct", "cpu_total_pct"):
        values = [x[key] for x in series]
        result[key] = dict(first=values[0], last=values[-1], low=min(values), high=max(values))
    return result


def check_session(rows):
    header, warm, *samples, row, tail, end = rows
    samples.append(tail)
    check([header["kind"], warm["kind"], row["kind"], end["kind"]] == ["host", "warmup", "trial", "complete"]
          and all(s["kind"] == "sample" for s in samples), "missing or extra record")
    n = header["periods"]
    verify_host(header["host"], 1, NAME)
    check(header["interval"] == INTERVAL and header["temperature"] == 0 and header["schema"]
          and header["max_tokens"] == 256 and end["runner_parallel"] == [1] and not end["warnings"],
          "experimental conditions")
    stats = resources(samples, end["elapsed"])
    attempts = warm["attempts"] + row["attempts"]
    bill = cost(attempts)
    check(len(warm["attempts"]) == 1 and warm["peak_client"] == row["peak_client"] == 1
          and bill["calls"] == end["calls"] <= n*3+1 and not bill["failed"] and not bill["missing"]
          and all(a["finish_reason"] == "stop" and len(a["usage"]) == 2 and 0 < a["usage"][0] < 4096
                  and all(type(t) is int and t >= 0 for t in a["usage"]) and a["key_format"] == "local-v1"
                  for a in attempts), "incomplete bill")
    packets = ordered(plan(n))
    check(row["planned_sha256"] == fingerprint(packets), "plan changed")
    events = unpack(packets, row["stamps"])
    ingress = row["ingress"]
    check(ingress["complete"] and not ingress["rejected"] and 0 < ingress["peak"] <= 256
          and 0 <= ingress["max_admission_ms"] <= max(e.at-e.issued for e in events)
          and ingress["accepted"] == ingress["consumed"] == len(events), "intake failure")
    check(events[-1].at <= row["elapsed_ms"] <= 1000 * end["elapsed"]
          and row["timeline"][-1][1] <= row["elapsed_ms"]+1, "trial clock")
    observer = Observer(row, samples[1:-1], events)
    run = recover(row, events, observer=observer)
    check(not observer.checkpoints and counts(observer) == row["final"] and not run["invalid"],
          "final state mismatch")
    return dict(periods=n, events=len(events), total=bill, warmup=cost(warm["attempts"]),
                elapsed_s=end["elapsed"], resources=stats, ingress=ingress, final=row["final"],
                event_lag_ms=distribution([e.at-e.issued for e in events]),
                **evaluate(run, events, n))

def provider_overlap(trial):
    """Count first-page requests entirely inside a chat call under every feasible clock offset."""
    calls, attempts, run = trial["run"]["calls"], trial["attempts"], trial["run"]
    low, high = clock_bounds(calls, attempts, trial["elapsed_ms"])
    requests = [a for a in attempts if a["kind"] == "chat"]
    # One producer alternates the initial query with the post-resume empty page.
    pages = [t for t in run["chats"] if t.get("intent") == "page/1"][::2]
    return sum(any(a["start_ms"]+.001 <= t["at"]+low
                   and t["at"]+t["done"]+1+high+.001 <= a["end_ms"] for a in requests) for t in pages)


def evaluate(run, events, n):
    # Evaluate visible evidence, independently of the engine's "current" and "delivered" states.
    messages = {e.key if e.source == "inbox" else "group/"+e.key: e for e in events
                if e.source in ("inbox", "group")}
    listings = {r["key"]: r["at"] for r in run["listed"]}
    check(len(listings) == len(run["listed"]) and set(listings) <= messages.keys(), "ambiguous listing")
    calls = run["calls"]
    query = [e for e in events if e.source == "chat"]
    replies = sorted(run["chats"], key=lambda r: (r["at"], not bool(r.get("route"))))
    pairs = {}
    for e in query:
        candidates = [j for j, r in enumerate(replies) if (e.at, e.value) == (r["at"], r["question"])]
        check(candidates, "missing query reply")
        pairs[e.issued] = replies.pop(candidates[0])
    check(len(query) == len(pairs) == n*5 and not replies, "unknown reply")
    explicit = [r for r in run["notifications"] if r["route"] == "explicit_mark"]
    expected = {f"m{i}-7" for i in range(0, n, 2)}
    shown = [r["key"] for r in explicit]
    high = [r for r in run["notifications"] if r["key"] == "case"]
    probe_calls = [c for c in calls if c["kind"] == "event"]
    check(len(high)+len(explicit) == len(run["notifications"]), "unexpected notification")
    positions = {k: dict(opportunities=0, listed=0, first=0, either=0, interrupted=0)
                 for k in ("early", "late")}
    ages, reads, math, probes, planned_math, planned_probe, planned_reads = [], [], [], [], [], [], []
    correct = valid_hot = empty = observed = during_chat = 0
    by_end = {c["end"]: c for c in probe_calls}
    for r in high:
        check(r["text"] == HOT and r["at"] in by_end, "unattributed high sample")
        c = by_end[r["at"]]
        t0 = c["ready"]
        probes.append(r["at"]-t0)
        original = [e for e in events if e.source == "probe" and e.at == t0 and e.value == "34"]
        check(original, "probe claim before sample")
        onset = (original[0].issued // PERIOD) * PERIOD + 5000
        planned_probe.append(r["at"]-onset)
        valid_hot += onset <= r["at"] < onset+2000 and r["display"] == HOT
    for i in range(n):
        base = i*PERIOD
        answer, first, second, probe, after = [pairs[base+t] for t in (1180, 1300, 1600, 5250, 18000)]
        correct += answer["answer"].strip() == str(53+i) and not answer["substituted"]
        math.append(answer["done"])
        planned_math.append(answer["at"]+answer["done"]-base-1180)
        during_chat += any(c["kind"] == "chat" and c["start"] <= first["at"] < c["end"] for c in calls)
        for t, r in zip((1300, 1600, 5250, 18000), (first, second, probe, after), strict=True):
            check(r.get("route") == "state", "expected a local query")
            reads.append(r["done"])
            planned_reads.append(r["at"]+r["done"]-base-t)
        empty += after["answer"].startswith("当前列表为空")
        target, = [e for e in messages.values() if base <= e.issued < base+PERIOD and "五分钟" in e.value]
        slot = positions["early" if target.issued == base+1200 else "late"]
        slot["opportunities"] += 1
        slot["listed"] += target.key in listings
        def exposed(page):
            return any(f"来信 {target.key}  " in line and target.value in line
                       for line in page["answer"].splitlines())
        slot["first"] += exposed(first)
        slot["either"] += exposed(first) or exposed(second)
        slot["interrupted"] += target.key in shown
        match = re.search(r"最近探头读数为 34\.0（(\d+) ms）", probe["answer"])
        if match:
            age = probe["at"]+probe["done"]-int(match[1])
            check(0 <= age <= 100, "stale probe evidence")
            ages.append(age)
            observed += HOT in probe["answer"]
    segment = min(15, n//2)
    window = {}
    for name, span in (("first", slice(0, segment)), ("last", slice(-segment, None))):
        turn = planned_reads[:4*segment] if name == "first" else planned_reads[-4*segment:]
        window[name] = dict(periods=segment, math_ms=distribution(math[span]),
                            planned_reads_ms=distribution(turn))
    return dict(peak_pending=run["max_pending"], model_calls=len(calls),
                queue_ms=distribution([c["start"]-c["ready"] for c in calls]),
                input_to_listing_ms=distribution([t-messages[k].at for k, t in listings.items()]),
                planned_to_listing_ms=distribution([t-messages[k].issued for k, t in listings.items()]),
                exposure=positions, empty_after_resume=empty, first_during_chat=during_chat,
                reads_ms=distribution(reads), planned_reads_ms=distribution(planned_reads),
                arithmetic=dict(correct=correct, done_ms=distribution(math), planned_ms=distribution(planned_math)),
                marked=dict(expected=len(expected), correct=len(set(shown) & expected),
                            extra=len(shown)-len(set(shown) & expected),
                            done_ms=distribution([r["at"]-messages[r["key"]].at for r in explicit])),
                paused_listed=sum(k.endswith("-8") for k in listings),
                probe=dict(expected=n, requested=len(probe_calls), notified=len(high), within_hot=valid_hot,
                           fresh_high_readings=len(ages), sustained=observed, age_ms=distribution(ages),
                           from_candidate_ms=distribution(probes), from_onset_ms=distribution(planned_probe)),
                windows=window)


def analyze(source):
    rows, sha = read(source)
    return dict(sha256=sha, **check_session(rows))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--check", type=Path)
    g.add_argument("--out", type=Path)
    args = p.parse_args()
    rows, sha = read(args.source)
    result = dict(sha256=sha, **check_session(rows))
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2)
            f.write("\n")
    if args.check:
        check(result == json.loads(args.check.read_text(encoding="utf-8")), "summary differs")
    print(result["total"], result["ingress"], result["final"])
    print(result["exposure"], result["arithmetic"], result["probe"])
    print("first-page reads entirely inside a client chat", provider_overlap(rows[-3]))
