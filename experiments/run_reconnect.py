"""Paired, deterministic two-source replay. SQLite in memory, no live messaging."""
import argparse
from contextlib import closing, contextmanager
from itertools import permutations, product
from pathlib import Path
import sqlite3

from eventlab.attention import ALLOW, QUIET
from .outbox import accept, deliver, initialize
from .reconnect import Head, LANES, MODES, Page, Retry, retry_one
from .record import write_line
from .run_restart import MAIL, snapshot

UNDO = "撤回来信 a"
MAIL_EDITS = {"stable": (), "repeat": (MAIL, MAIL), "withdraw": (MAIL, UNDO),
              "return": (UNDO, MAIL), "unmark": (MAIL.removeprefix("加急"), MAIL)}
CONTROL_EDITS = {"stable": (), "repeat": (ALLOW, ALLOW), "deny": (ALLOW, QUIET), "renew": (QUIET, ALLOW)}
TIMES = {"fast": (20, 40, 60, 80), "middle": (20, 60, 140, 220), "slow": (20, 60, 140, 480)}
ORDERS = sorted({"".join(p) for p in permutations("MMCC")})
START = {"mail": "alpha", "control": "beta"}
INITIAL = {"mail": MAIL, "control": ALLOW}
SESSION, BOOT = 1, "second"


@contextmanager
def stores():
    with closing(sqlite3.connect(":memory:")) as s, closing(sqlite3.connect(":memory:")) as r:
        yield s, r


class Interrupted(Exception):
    pass


def prepare(s, r, prior):
    initialize(s, r)
    accept(s, SESSION, "grant", ALLOW)
    accept(s, SESSION, "mail", MAIL)

    def cut(point):
        if point == ("received" if prior else "attempted"):
            raise Interrupted()

    try:
        deliver(s, r, SESSION, "mail", "guarded", cut)
    except Interrupted:
        pass
    else:
        raise RuntimeError("missed interruption")
    before = snapshot(s, r, SESSION)
    if before["effects"] != prior or before["state"] != "attempted" or not before["eligible"]:
        raise RuntimeError("bad starting point")
    return before["sender_hash"]


def initial(mode):
    return {lane: Head(1, line, 1 if mode == "generation" else None) for lane, line in INITIAL.items()}


def source(lane, edits, empty, *, history, generations):
    """Positions count repeats. Generations count only changes to this scoped state."""
    value, generation, position = INITIAL[lane], 1, 1
    rows = []
    for new in edits:
        generation += int(value != new)
        value, position = new, position + 1
        if history:
            rows.append((position, new))
    end = Head(position, value, generation if generations else None)
    split = 0 if empty else 1
    return (Page(SESSION, BOOT, lane, START[lane], following="continue", changes=tuple(rows[:split])),
            Page(SESSION, BOOT, lane, "continue", end=end, changes=tuple(rows[split:])))


def arrivals(trial, edits, order, empty, times):
    channels = {sym: iter(source(lane, content, empty, history=trial.ordered,
                                generations=trial.mode == "generation"))
                for sym, lane, content in zip("MC", LANES, edits)}
    for at, channel in zip(times, order):
        if at > trial.cutoff:
            return
        yield at, (next(channels[channel]),)


def run(base, mode, changes, order, empty, times):
    with stores() as (s, r):
        base[0].backup(s)
        base[1].backup(r)
        trial = Retry(SESSION, BOOT, mode, initial(mode), START)
        observed = []
        result = retry_one(s, r, "mail", trial, arrivals(trial, changes, order, empty, times), observed.append)
        effects = r.execute("SELECT packet,unique_id FROM effects").fetchall()
        if any(row != ("mail", "mail") for row in effects):
            raise RuntimeError("unrelated effect")
        state, = s.execute("SELECT state FROM outgoing WHERE stream=1 AND packet='mail'").fetchone()
        return dict(at=trial.time, result=result, attempts=observed.count("receipt_open"),
                    effects=len(effects), state=state)


def pairs():
    signature = None
    for prior in (0, 1):
        with stores() as base:
            digest = prepare(*base, prior)
            if signature is not None and digest != signature:
                raise RuntimeError("not the same sender state")
            signature = digest
            for mail, control, order, empty, timing in product(MAIL_EDITS, CONTROL_EDITS, ORDERS, (False, True), TIMES):
                changes = MAIL_EDITS[mail], CONTROL_EDITS[control]
                arms = {m: run(base, m, changes, order, empty, TIMES[timing]) for m in MODES}
                yield dict(mail=mail, control=control, order=order, empty=empty, timing=timing, prior=prior,
                           sender_hash=digest, arms=arms)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="new JSONL output file")
    args = parser.parse_args()
    with args.file.open("x", encoding="utf-8", newline="\n") as f:
        for i, row in enumerate(pairs(), 1):
            write_line(f, **row)
    print(i, "paired histories,", i*len(MODES), "isolated in-memory runs")


if __name__ == "__main__":
    main()
