"""Validate actual public prompts and timings, and list delivered user turns verbatim."""
import argparse
import json
from pathlib import Path

from eventlab.dialogue import UserTurn
from eventlab.domain import State
from eventlab.model import Job
from eventlab.scoring import percentile
from .analyze_roles import check
from .dialogue_check import SIZE, messages, summary
from .record import fingerprint, recorded_job
from .report_roles import verify_host


def turns(row):
    inputs = messages(row["case"])
    task, = [e for e in inputs if e.source == "chat" and e.key == "task"]
    q, = [c for c in row["chats"] if c["at"] == task.at]
    a, = [c for c in row["attempts"] if c["kind"] == "chat"]
    r, = [c for c in row["receipts"] if c["kind"] == "chat"]
    check(q["question"] == task.value and a["keys"] == [task.key] and r["ready"] == a["ready"] == task.at
          and r["end"] >= r["start"] >= task.at and r["end"] - task.at == q["done"]
          and r["start"] - task.at == q["wait"] and a["usage"] == r["usage"]
          and r["finish_reason"] == a["finish_reason"] == "stop", "misattributed user turn")
    first = None if a["first_ms"] is None else q["wait"] + a["first_ms"]
    check(q["first"] == first, "first text mismatch")
    job = (UserTurn if row["split"] else Job)("chat", task.at, (task,), context=q["at_start"])
    job = recorded_job(job, a)
    check(a["input_sha256"] == fingerprint(job.messages()), "task prompt changed")
    latest = State()
    for e in inputs:
        if e.at <= r["end"]:
            latest.apply(e)
    now = job.chat_context(latest, r["end"])
    expected = "生成期间状态有变化。最新记录：" + now if now != job.context else a["text"]
    check(q["answer"] == expected and q["substituted"] == (now != job.context), "bad substitution")
    closed = [c for c in row["chats"] if c is not q]
    check(len(closed) == int(row["case"] >= SIZE - 2), "lost state query")
    for c in closed:
        question, = [e for e in inputs if e.at == c["at"] and e.source == "chat" and e.key != "task"]
        state = State()
        for e in inputs:
            if e.at <= c["at"] + c["done"]:
                state.apply(e)
        check(c["question"] == question.value and c["route"] == "state" and c["first"] is None
              and c["answer"] == state.read("mentions", question.value, c["at"] + c["done"]),
              "state read mismatch")
    return q, closed


def report(path):
    summary(path)
    all_rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    verify_host(all_rows[0]["host"], 1, "llama3.1:8b")
    snapshots = [r["resident"] for r in all_rows if r["kind"] == "checkpoint"]
    check(len(snapshots) == 4 and all(x["size"] == x["size_vram"] for x in snapshots), "GPU residency")
    for split in (False, True):
        chats, reads = [], []
        for row in all_rows:
            if row["kind"] == "trial" and row["split"] == split:
                q, closed = turns(row)
                chats.append(q)
                reads.extend(c["done"] for c in closed)
                print(row["repeat"], row["case"], split, q["answer"].replace("\n", " / "))
        for k in ("first", "done"):
            values = [q[k] for q in chats if q[k] is not None]
            print(k, len(values), *(percentile(values, p) for p in (.5, .95)))
        print("state reads ms", reads)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    report(parser.parse_args().file)
