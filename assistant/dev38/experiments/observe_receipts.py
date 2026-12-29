"""Re-inject already recorded single-slot replies. No new inference, no answer key."""
import json
from collections import Counter
from pathlib import Path

from eventlab.model import Reply
from eventlab.review_receipts import RecordedReview
from eventlab.triage import METHODS, feed
from .analyze_roles import audit, check
from .corpus import data
from .record import fingerprint
from .run_roles import EXAMPLE

EVIDENCE = Path(__file__).resolve().parents[1] / "evidence"


def replay(row, texts, role, gap, protocol):
    audit(row, texts, role, gap, 1, protocol)
    engine = RecordedReview(row["policy"], role, 1, protocol)
    events = feed(texts, gap)
    # Polling can close an expired window after the nominal deadline. Replay the
    # observed enqueue stamps rather than inventing ideal timer wake-ups.
    schedule = [(e.at, 0, e) for e in events]
    schedule.extend((r["ready"], 1, None) for r in row["receipts"] if r["kind"] == "event")
    schedule.sort(key=lambda x: x[:2])
    i = 0

    def advance(at):
        nonlocal i
        while i < len(schedule) and schedule[i][0] <= at:
            time, _, event = schedule[i]
            if event is None:
                engine.flush(time)
            else:
                engine.arrive(event)
            i += 1

    last = 0
    for c, a in zip(row["receipts"], row["attempts"], strict=True):
        start, end = c["start"], c["end"]
        check(start >= last, "overlap in a single-slot trace")
        advance(start)
        job = engine.take(start)
        check(job is not None and job.ready == a["ready"] and fingerprint(job.messages()) == a["input_sha256"]
              and [e.key for e in job.events] == a["keys"], "cannot replay the recorded batch")
        advance(end)
        engine.finish(job, start, end, Reply(a["text"], a["first_ms"], a["usage"], a["finish_reason"]))
        last = end
    advance(max(last, events[-1].at))
    check(not engine.pending and not engine.buffer, "unfinished work")
    out, ledger = engine.out, engine.ledger
    check(out["notifications"] == row["alerts"] and out["chats"] == row["chats"]
          and out["excluded"] == row["excluded"] and out["invalid"] == row["invalid"], "output drift")
    check([(d.item, d.at, d.text) for d in ledger.deliveries] ==
          [(n["key"], n["at"], n["display"]) for n in row["alerts"]], "missing delivery")
    check([r.event for r in ledger.receipts] == [e for e in events if e.source == "group"], "lost input")
    check([r.event.key for r in ledger.pending_semantic() if r.reason == "filtered"] == row["excluded"],
          "lost excluded message")
    check(all(ledger.view(d.item)["read_at"] is None and ledger.view(d.item)["handled_at"] is None
              for d in ledger.deliveries), "invented feedback")
    return Counter(r.reason if r.disposition == "semantic_pending" else r.disposition for r in ledger.receipts)


def observe():
    (sample,), digest = data(EXAMPLE)
    totals = {p: Counter() for p in METHODS}
    for model in ("3b", "8b"):
        for tag in ("1", "vote"):
            path = EVIDENCE / f"public-{model}-{tag}.jsonl"
            raw = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            h = raw[0]
            check(h["host"]["slots"] == 1 and h["input_sha256"] == digest, "wrong corpus or slot count")
            rows = [r for r in raw if r["kind"] == "trial" and r["policy"] != "idle"]
            check(Counter((t["policy"], t["case"]) for t in rows) ==
                  Counter((p, c) for p in METHODS for c in (0, 1)), "unpaired policy")
            for r in rows:
                role = sample["profiles"][r["case"]]
                totals[r["policy"]].update(replay(r, sample["messages"], role, h["gap"], h.get("protocol", "index")))
    return {k: dict(v) for k, v in totals.items()}


if __name__ == "__main__":
    print(json.dumps(observe(), sort_keys=True, indent=2))
