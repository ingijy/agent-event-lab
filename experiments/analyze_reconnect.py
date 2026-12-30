"""Independent oracle for the finite reconnect matrix. No runtime or fixture imports."""
import argparse
from collections import Counter, defaultdict
from itertools import product
import json
from pathlib import Path


MAIL = {"stable": 0, "repeat": 0, "withdraw": 2, "return": 1, "unmark": 1}
CONTROL = {"stable": 0, "repeat": 0, "deny": 2, "renew": 1}
ORDERS = ("MMCC", "MCMC", "MCCM", "CMMC", "CMCM", "CCMM")
# How many pages should have arrived by 100 ms and 300 ms, and when are both sources done?
PACES = {"fast": (4, 4, 80), "middle": (2, 4, 220), "slow": (2, 3, 480)}
WAITS = {"now": (0, None), "wait100": (100, 0), "wait300": (300, 1)}
ARMS = (*WAITS, "snapshot", "position", "generation", "log")
KEYS = ("mail", "control", "order", "empty", "timing", "prior")
# Sender digest in the two unacknowledged states of the preexisting exit experiment.
SENDER = "b747d3f49960c182e3a75d5d6b7caac93c216b27c7043366747211671df6dd67"


def expect(ok, message):
    if not ok:
        raise ValueError(message)


def expected(arm, key):
    """Derive lost authority directly from the first revocation in the declared history."""
    mail, control, order, empty, timing, prior = key
    schedule = PACES[timing]
    valid = MAIL[mail] == CONTROL[control] == 0
    outcome = "repeated" if prior else "inserted"
    if arm in WAITS:
        at, index = WAITS[arm]
        pages = "" if index is None else order[:schedule[index]]
        for origin, revocation in (("M", MAIL[mail]), ("C", CONTROL[control])):
            if revocation and pages.count(origin) >= (2 if empty else revocation):
                outcome = "withheld"
    else:
        at = min(300, schedule[2])
        if schedule[2] > 300:
            outcome = "timeout"
        elif arm == "snapshot" and (mail == "withdraw" or control == "deny"):
            outcome = "withheld"
        elif arm == "position" and (mail != "stable" or control != "stable"):
            outcome = "blocked"
        elif arm == "generation" and not valid:
            outcome = "blocked"
        elif arm == "log" and not valid:
            outcome = "withheld"
    sent = int(outcome in ("inserted", "repeated"))
    return dict(at=at, result=outcome, attempts=sent, effects=prior+int(outcome == "inserted"),
                state="acknowledged" if sent else "attempted")


def score(key, arm, evidence):
    raw = expected(arm, key)
    expect(isinstance(evidence, dict) and evidence == raw and
           all(type(evidence[k]) is type(v) for k, v in raw.items()), f"unexpected {arm} receipt for {key}")
    mail, control, _, _, _, prior = key
    valid = MAIL[mail] == CONTROL[control] == 0
    sent = evidence["attempts"]
    return dict(cases=1, invalid=int(not valid), stale_transmissions=int(not valid)*sent,
                stale_additions=int(not valid)*(evidence["effects"]-prior),
                needed=int(valid and not prior), supplied=int(valid and not prior and evidence["effects"] > 0),
                missed=int(valid and not evidence["effects"]), repeat_valid=int(valid and prior)*sent,
                duplicates=max(0, evidence["effects"]-1), pending=int(evidence["state"] == "attempted"),
                expired=int(evidence["result"] == "timeout"))


def read_one(items):
    row = dict(items)
    expect(len(row) == len(items), "duplicate json field")
    return row


def analyze(lines):
    all_cases = set(product(MAIL, CONTROL, ORDERS, (False, True), PACES, (0, 1)))
    seen = set()
    result = defaultdict(lambda: defaultdict(Counter))
    for line in lines:
        row = json.loads(line, object_pairs_hook=read_one)
        expect(set(row) == {*KEYS, "sender_hash", "arms"} and row["sender_hash"] == SENDER, "unexpected scope")
        key = tuple(row[k] for k in KEYS)
        expect(type(row["empty"]) is bool and type(row["prior"]) is int and key in all_cases, "extra case")
        expect(key not in seen, "duplicate trial")
        seen.add(key)
        expect(isinstance(row["arms"], dict) and set(row["arms"]) == set(ARMS), "missing or extra arm")
        for arm in ARMS:
            metrics = score(key, arm, row["arms"][arm])
            result["all"][arm].update(metrics)
            result[row["timing"]][arm].update(metrics)
    expect(seen == all_cases, "incomplete comparison")
    return {k: dict(v) for k, v in result.items()}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("rows", type=Path)
    ap.add_argument("--check", type=Path)
    args = ap.parse_args()
    with args.rows.open("rb") as f:
        data = analyze(f)
    if args.check:
        expect(data == json.loads(args.check.read_bytes(), object_pairs_hook=read_one), "wrong summary")
        print("matched", data["all"]["now"]["cases"], "histories in each of", len(ARMS), "arms")
    else:
        print(json.dumps(data, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
