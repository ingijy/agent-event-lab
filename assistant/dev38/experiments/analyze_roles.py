"""Offline pairing and accounting for run_roles. Only this process reads the answer file."""
import argparse
import json
from collections import Counter
from pathlib import Path

from eventlab.cli import fingerprint
from eventlab.model import Job
from eventlab.scoring import percentile, score
from eventlab.triage import LIMIT, METHODS, Review, admitted, eligible, feed
from .corpus import data, inputs
from .record import cost, fingerprint as prompt_hash


def check(ok, message):
    if not ok:
        raise ValueError(message)


def ratio(n, d):
    return round(n / d, 5) if d else None


def targets(texts, roles):
    check(len(roles) == 2, "unpaired truth")
    result = []
    for profile in roles:
        positions = profile["need"]
        check(all(type(i) is int and 1 <= i <= len(texts) for i in positions)
              and len(set(positions)) == len(positions), "invalid truth")
        result.append({i - 1 for i in positions})
    return result


def audit(row, texts, role, gap, slots, protocol="index", require_schema=False):
    """Check coverage, chronology, attribution and use of billed outputs before ranking."""
    events = feed(texts, gap)
    check(row["input_hash"] == fingerprint(events), "stream mismatch")
    check(not row["error"] and 0 < row["peak_client"] <= slots, "failed trial or illegal concurrency")
    attempts, receipts = row["attempts"], row["receipts"]
    check(len(attempts) == len(receipts) and not any(a.get("error") for a in attempts), "lost attempt")
    # With strictly spaced arrivals, every job of the same kind has a distinct ready time.
    tickets = {(c["kind"], c["ready"]): c for c in receipts}
    check(len(tickets) == len(receipts), "ambiguous receipts")
    questions = {e.at: e for e in events if e.source == "chat"}
    group = {e.key: e for e in events if e.source == "group"}
    reviewed, chose, answers, invalid = [], [], [], 0
    for a in attempts:
        check(a["end_ms"] >= a["start_ms"] >= a["ready"], "clock order")
        c = tickets.pop((a["kind"], a["ready"]), None)
        check(c and c["end"] >= c["start"] >= c["ready"] and c["usage"] == a["usage"]
              and c["finish_reason"] == a["finish_reason"] and c["items"] == len(a["keys"]),
              "billing or dispatch mismatch")
        if a["usage"] is not None:
            check(len(a["usage"]) == 2 and all(type(n) is int and n >= 0 for n in a["usage"])
                  and a["usage"][0] > 0, "invalid token counts")
        if a["finish_reason"] not in ("stop", None):
            invalid += 1
        if a["kind"] != "event":
            check(a["kind"] == "chat" and a["ready"] in questions, "unsupported call")
            q = questions[a["ready"]]
            job = Job("chat", q.at, (q,), context="集合地点为东门。")
            check(a["keys"] == [q.key] and prompt_hash(job.messages()) == a["input_sha256"],
                  "changed question or context")
            if a["finish_reason"] in ("stop", None):
                wait = c["start"] - q.at
                first = None if a["first_ms"] is None else wait + a["first_ms"]
                answers.append(dict(at=q.at, wait=wait, first=first, done=c["end"] - q.at,
                                    question=q.value, answer=a["text"], substituted=False, at_start=job.context))
            continue
        batch = tuple(group[k] for k in a["keys"])
        check(1 <= len(batch) <= (1 if row["policy"] == "each" else LIMIT), "review size")
        check(max(e.at for e in batch) <= a["start_ms"], "future observation")
        keys = tuple("group/" + k for k in a["keys"])
        job = Review("event", a["ready"], batch, keys, context=role, protocol=protocol)
        check(prompt_hash(job.messages()) == a["input_sha256"], "input differs from declared review")
        if require_schema or "schema_sha256" in a:
            check(prompt_hash(job.response_schema()) == a.get("schema_sha256"), "schema mismatch")
        reviewed.extend(a["keys"])
        if a["finish_reason"] in ("stop", None):
            try:
                chose.extend((key, c["end"]) for key in job.select(a["text"]))
            except (TypeError, ValueError):
                invalid += 1
    check(invalid == row["invalid"], "invalid decisions not accounted for")
    check(Counter(reviewed + row["excluded"]) == Counter(group.keys()), "lost or repeated message")
    exclusions = [k for k, e in group.items() if not eligible(row["policy"], e.value, role)]
    check(row["excluded"] == exclusions, "unexpected filtering")
    check(Counter(chose) == Counter((n["key"], n["at"]) for n in row["alerts"]), "decision/delivery mismatch")
    for n in row["alerts"]:
        event = group[n["key"].removeprefix("group/")]
        check(n["text"] == n["display"] == event.value and n["at"] >= event.at, "bad display")
    check(sorted(a["ready"] for a in attempts if a["kind"] == "chat") ==
          [e.at for e in events if e.source == "chat"], "lost chat")
    check(sorted(row["chats"], key=lambda x: x["at"]) == sorted(answers, key=lambda x: x["at"]),
          "chat delivery or timestamp mismatch")


def counts(expected, observed, implicit):
    tp = len(expected & observed)
    fp, fn = len(observed - expected), len(expected - observed)
    return dict(expected=len(expected), tp=tp, fp=fp, fn=fn, precision=ratio(tp, len(observed)),
                false_share=ratio(fp, len(observed)), missed_rate=ratio(fn, len(expected)),
                implicit_expected=len(expected & implicit), implicit_tp=len(expected & observed & implicit),
                direct_expected=len(expected - implicit), direct_tp=len((expected - implicit) & observed))


def agreement(lookup, predictions, repeats):
    """Count each differing pair once, requiring correct answers on both sides."""
    n = correct = 0
    for case in range(0, len(lookup), 2):
        for i in lookup[case] ^ lookup[case + 1]:
            for r in range(repeats):
                n += 1
                correct += all(((r, c, i) in predictions) == (i in lookup[c]) for c in (case, case + 1))
    return dict(contrast_pairs=n, correct_both=correct)


def section(rows, streams, lookup, repeat, gap):
    attempts, truth, sent, filtered, implicit = [], set(), set(), set(), set()
    chat_first, chat_done, latencies, drain, waits = [], [], [], [], []
    invalid = timely = grounded = n_inputs = 0
    for row in rows:
        r, case = row["repeat"], row["case"]
        texts = [] if row["policy"] == "idle" else streams[case // 2]["messages"]
        need = lookup[case] if texts else set()
        n_inputs += len(texts)
        truth.update((r, case, i) for i in need)
        implicit.update((r, case, i) for i, t in enumerate(texts) if not t.startswith("@我 "))
        filtered.update((r, case, int(k[2:])) for k in row["excluded"])
        sent.update((r, case, int(n["key"].split("-")[-1])) for n in row["alerts"])
        required = [[f"group/m-{i}", texts[i], i * gap, i * gap + 1500, None] for i in sorted(need)]
        m = score(row["alerts"], required)
        timely += m["timely"]
        latencies.extend(m["latencies"])
        for chat in row["chats"]:
            if chat["first"] is not None:
                chat_first.append(chat["first"])
            chat_done.append(chat["done"])
            waits.append(chat["wait"])
            answer = chat["answer"]
            grounded += "东门" in answer and not any(w in answer for w in ("西门", "南门", "北门", "不是东门"))
        attempts += row["attempts"]
        invalid += row["invalid"]
        last = max(590, (len(texts) - 1) * gap)
        drain.append(max(0, max(c["end"] for c in row["receipts"]) - last))
    bills = cost(attempts)
    bills["chat_known"] = cost([a for a in attempts if a["kind"] == "chat"])["known"]
    bills["event_known"] = bills["known"] - bills["chat_known"]
    bills["unstated_stop"] = sum(a["finish_reason"] is None for a in attempts)
    bills["valid_for_ratio"] = not (invalid or bills["missing"] or bills["failed"] or bills["unstated_stop"])
    def tails(values):
        return dict(n=len(values), p50=percentile(values, .5), p95=percentile(values, .95))
    return dict(rows=len(rows), messages=n_inputs, **counts(truth, sent, implicit),
                **(agreement(lookup, sent, repeat) if n_inputs else {}),
                **bills, invalid=invalid, excluded=len(filtered), lost_before_review=len(filtered & truth),
                timely=timely, late=len(latencies) - timely, alert_ms=tails(latencies),
                chat_expected=2 * len(rows), chat_gate_hits=grounded, first_ms=tails(chat_first),
                delivered_ms=tails(chat_done), chat_wait_ms=tails(waits),
                peak_unstarted=max(r["unstarted_peak"] for r in rows),
                peak_client=max(r["peak_client"] for r in rows), drain_ms=tails(drain),
                missed_positions=sorted(truth - sent), false_positions=sorted(sent - truth))


def analyze(path, observations, answers):
    streams, digest = inputs(observations)
    labels, truth_hash = data(answers)
    check(len(streams) == len(labels), "unpaired streams")
    lookup = [s for stream, pair in zip(streams, labels) for s in targets(stream["messages"], pair)]
    raw = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
    check(raw and raw[0]["kind"] == "host" and raw[-1]["kind"] == "complete", "incomplete run")
    header, end = raw[0], raw[-1]
    check(header["input_sha256"] == digest and not end["warnings"], "wrong observations or truncation")
    check(header["schema"] and header["temperature"] == 0, "wrong inference parameters")
    slots, repeats, gap = header["host"]["slots"], header["rounds"], header["gap"]
    trials = [r for r in raw if r["kind"] == "trial"]
    warm, = [r for r in raw if r["kind"] == "warmup"]
    check(len(warm["attempts"]) == 1 and end["calls"] == 1 + sum(len(t["attempts"]) for t in trials),
          "attempt count mismatch")
    expected = {(r, i, m) for r in range(repeats) for i in range(len(lookup)) for m in METHODS}
    expected.update((r, 0, "idle") for r in range(repeats))
    check(len(trials) == len(expected) and {(t["repeat"], t["case"], t["policy"]) for t in trials}
          == expected, "incomplete or duplicate comparison")
    for row in trials:
        case = row["case"]
        stream = streams[case // 2]
        audit(row, [] if row["policy"] == "idle" else stream["messages"],
              stream["profiles"][case % 2], gap, slots, header.get("protocol", "index"), "protocol" in header)
    stats = {m: section([t for t in trials if t["policy"] == m], streams, lookup, repeats, gap)
             for m in (*METHODS, "idle")}
    base = stats["each"]
    for method in METHODS:
        result = stats[method]
        valid = base["valid_for_ratio"] and result["valid_for_ratio"] and base["known"]
        result["saving"] = round(1 - result["known"] / base["known"], 5) if valid else None
    rule, need, indirect = set(), set(), set()
    for i, targets_i in enumerate(lookup):
        stream = streams[i // 2]
        need.update((0, i, j) for j in targets_i)
        for j, text in enumerate(stream["messages"]):
            if not text.startswith("@我 "):
                indirect.add((0, i, j))
            if admitted(text, stream["profiles"][i % 2]):
                rule.add((0, i, j))
    return dict(host=header["host"], protocol=header.get("protocol", "index"),
                input_sha256=digest, truth_sha256=truth_hash, rounds=repeats,
                gap=gap, warmup=cost(warm["attempts"]), elapsed_s=end["elapsed_s"],
                rule_once={**counts(need, rule, indirect), **agreement(lookup, rule, 1)},
                policies=stats, resources=[r["sample"] for r in raw if r["kind"] == "checkpoint"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("raw", type=Path)
    parser.add_argument("--inputs", type=Path, default=Path(__file__).with_name("example.json"))
    parser.add_argument("--answers", type=Path, default=Path(__file__).with_name("example-answers.json"))
    parser.add_argument("--out", type=Path)
    a = parser.parse_args()
    report = analyze(a.raw, a.inputs, a.answers)
    if a.out:
        with a.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
    for m, v in report["policies"].items():
        print(m, {k: v[k] for k in ("calls", "invalid", "known", "saving", "tp", "fp", "fn", "timely") if k in v})
