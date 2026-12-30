"""Score interruption effects at the recipient. No policy imports or message sending."""
import argparse
from collections import Counter
from contextlib import closing
from itertools import product
import json
from pathlib import Path
import sqlite3

from .analyze_roles import check
from .report_roles import read

POLICIES = ("once", "retry", "guarded", "unchecked")
# state on sender, number of committed effects before recovery
EXPECTED = {"input_open": ("absent", 0), "input_committed": ("ready", 0),
            "attempted": ("attempted", 0), "receipt_open": ("attempted", 0),
            "received": ("attempted", 1), "acknowledged": ("acknowledged", 1)}
CHANGES = {"same", "withdraw", "replace", "handled", "read", "revoke", "pause", "unmark", "stable"}


def measure(before, branch):
    change, after = branch["change"], branch["after"]
    valid = change in ("stable", "same")
    check(branch["first_ingest"] is (before["state"] == "absent")
          and after["inputs"] == 2 + (0 if change == "stable" else 2 if change in ("revoke", "pause", "unmark") else 1)
          and after["versions"] == 1 + (change == "replace") and after["eligible"] is valid
          and after["active"] == int(change not in ("withdraw", "handled", "pause"))
          and after["read"] is (change == "read") and after["handled"] is (change == "handled"),
          "unexpected recovered attention state")
    sent, second = branch["attempts"]
    contacted = sent in ("inserted", "repeated")
    check(second in ("confirmed", "unknown", "withheld")
          and (contacted or sent == second) and (sent != "repeated" or before["effects"] == 1)
          and after["effects"] == before["effects"] + int(sent == "inserted")
          and ((second == "confirmed") == (after["state"] == "acknowledged"))
          and (second != "confirmed" or after["effects"] >= 1)
          and (after["state"] in ("acknowledged", "attempted", "ready")), "incoherent receipt")
    return dict(cases=1, missing=int(valid and after["effects"] == 0),
                duplicates=max(0, after["effects"]-1), added=int(not valid and sent == "inserted"),
                contacted=int(not valid and contacted), unknown=int(after["state"] == "attempted"),
                prior=before["effects"], rows=after["effects"])


def audit_stores(folder, rows):
    """Read only the newly created, completed experiment stores when explicitly requested."""
    def db(file):
        return closing(sqlite3.connect((folder/file).resolve().as_uri()+"?mode=ro", uri=True))
    with db("sender.sqlite3") as left, db("recipient.sqlite3") as right:
        for c in (left, right):
            check(c.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "database integrity")
        check(left.execute("SELECT COUNT(*) FROM inputs").fetchone() == (len(rows)*2,)
              and left.execute("SELECT COUNT(*) FROM outgoing").fetchone() == (len(rows),), "unexpected log size")
        counts = dict(right.execute("SELECT stream,COUNT(*) FROM effects GROUP BY stream"))
        check(set(counts) <= set(range(len(rows))), "unknown receipt")
        for i, r in enumerate(rows):
            state = left.execute("SELECT packet,ref,body,state FROM outgoing WHERE stream=?", (i,)).fetchone()
            bodies = right.execute("SELECT packet,body FROM effects WHERE stream=?", (i,)).fetchall()
            check(state and state[:2] == ("mail", 1) and state[-1] == r["reopened"]["state"]
                  and all(x == ("mail", state[2]) for x in bodies)
                  and counts.get(i, 0) == r["reopened"]["effects"], "trace differs from disk")


def analyze(path, stores=None):
    rows, sha = read(path)
    start, end = rows[0], rows[-1]
    pairs = list(product(POLICIES, EXPECTED))
    check(start["kind"] == "start" and start["settings"] == dict(journal="delete", synchronous="FULL")
          and start["stream_hash"] == "5cdd5537fe3631ca1188d4d01d3090622efbeb77753ed8477cacc875b3d42fca"
          and end["kind"] == "complete" and end["streams"] == len(pairs), "scope")
    totals = {p: {g: Counter() for g in ("stable", "same", "hold")} for p in POLICIES}
    signatures = {}
    for i, (row, (policy, cut)) in enumerate(zip(rows[1:-1], pairs, strict=True)):
        check(row["kind"] == "restart" and row["trial"] == i and (row["policy"], row["cut"]) == (policy, cut)
              and row["code"] == 91 + list(EXPECTED).index(cut), "unplanned exit")
        b = row["before"]
        initial = cut == "input_open"
        check((b["state"], b["effects"]) == EXPECTED[cut] and b["inputs"] == (1 if initial else 2)
              and b["active"] == b["versions"] == int(not initial) and not b["read"] and not b["handled"],
              "wrong recovery boundary")
        signatures.setdefault(b["state"], set()).add(b["sender_hash"])
        branches = row["outcomes"]
        check(len(branches) == len(CHANGES) and {v["change"] for v in branches} == CHANGES, "incomplete matrix")
        for branch in branches:
            key = branch["change"]
            if key == "stable":
                check(row["reopened"] == branch["after"], "second open")
            totals[policy][key if key in ("stable", "same") else "hold"].update(measure(b, branch))
    check(len(signatures["attempted"]) == 1, "the two sender views differ")
    if stores:
        audit_stores(stores, rows[1:-1])
    return dict(sha256=sha, exits=len(pairs), cloned=len(pairs)*(len(CHANGES)-1),
                attempted_hash=next(iter(signatures["attempted"])), store_bytes=end["store_bytes"],
                totals={p: {g: dict(c) for g, c in sets.items()} for p, sets in totals.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--stores", type=Path)
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--check", type=Path)
    output.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = analyze(args.source, args.stores)
    if args.check:
        check(result == json.loads(args.check.read_bytes()), "report differs")
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, indent=2, sort_keys=True)
            f.write("\n")
    print("physical exits", result["exits"], "alternative in-memory recoveries", result["cloned"])
    print("policy group cases lost extras prohibited_contact new_after_hold outcome_unknown recipient_rows")
    for name, groups in result["totals"].items():
        for key, counts in groups.items():
            print(name, key, *(counts[k] for k in ("cases", "missing", "duplicates", "contacted",
                                                   "added", "unknown", "rows")))
