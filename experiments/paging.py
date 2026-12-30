"""Finite enumeration of concurrent updates between two reads. No model or terminal input."""
from argparse import ArgumentParser
from itertools import product
import json
from pathlib import Path
import re

from eventlab.attention import AttentionEngine
from eventlab.domain import Event

ACTIONS = ("keep", "withdraw", "edit", "handle")
PATTERN = re.compile(r"^版本 ([1-9][0-9]*)（", re.MULTILINE)


def refs(text):
    return [int(x) for x in PATTERN.findall(text)]


def respond(engine, at, text):
    engine.arrive(Event(at, "chat", "q", at, text))
    engine.flush(at)
    answers = engine.prepare_reads(at)
    engine.commit_reads(answers, at, at)
    if len(answers) != 1:
        raise ValueError("expected one local reply")
    return answers[0]


def example(actions):
    engine = AttentionEngine(cursor_hints=True)
    for i in range(1, 9):
        engine.arrive(Event(0, "inbox", f"m{i}", 1, "@我 有文件待核"))
    engine.flush(0)
    first = respond(engine, 1, "查看列表")
    if refs(first) != [8, 7, 6, 5] or "查看更早 5" not in first:
        raise ValueError("initial presentation")
    for i, action in enumerate(actions, 1):
        if action == "keep":
            continue
        if action == "handle":
            e = Event(2, "control", "prefs", i, f"标为已处理 {i}")
        else:
            e = Event(2, "inbox", f"m{i}", 2, "撤回" if action == "withdraw" else "@我 重新核对")
        engine.arrive(e)
    engine.flush(2)
    return engine


def compare():
    result = {}
    for added in (0, 1):
        result[str(added)] = dict(histories=0, still_unseen=0, offset_missed=0, offset_repeated=0,
                                  offset_histories_with_loss=0, cursor_missed=0, cursor_extra=0)
    for actions in product(ACTIONS, repeat=8):
        engine = example(actions)
        wanted = [i for i in range(4, 0, -1) if actions[i-1] == "keep"]
        for added in (0, 1):
            t = 3 + 2*added
            if added:
                engine.arrive(Event(t, "inbox", "new", 1, "@我 新到"))
                engine.flush(t)
            old = respond(engine, t, "查看列表 2")
            shown = refs(old)
            if "查看更早" in old:  # Nine live items at most. Follow all numbered pages.
                shown += refs(respond(engine, t, "查看列表 3"))
            earlier = refs(respond(engine, t+1, "查看更早 5"))
            missing = len(set(wanted) - set(shown))
            r = result[str(added)]
            r["histories"] += 1
            r["still_unseen"] += len(wanted)
            r["offset_missed"] += missing
            r["offset_repeated"] += len(set(shown) & {5, 6, 7, 8})
            r["offset_histories_with_loss"] += bool(missing)
            r["cursor_missed"] += len(set(wanted) - set(earlier))
            r["cursor_extra"] += len(earlier) - len(set(wanted) & set(earlier))
            if (earlier != wanted or engine.pending or engine.out["calls"] or engine.out["notifications"]
                    or any(rev.read_at is not None for rev in engine.by_ref.values())):
                raise ValueError((actions, added, wanted, earlier))
    return result


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--check", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    counts = compare()
    if args.check and counts != json.loads(args.check.read_text(encoding="utf-8")):
        raise ValueError("paging counts differ")
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as file:
            json.dump(counts, file, indent=2)
            file.write("\n")
    print(counts)
