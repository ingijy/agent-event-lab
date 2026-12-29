"""Offline, same-side comparison of two successive failures in an append-only live ledger.

Use verified snapshots: BEFORE has one open ticket, then two successive snapshots
have none open and each adds one closed work failure. Optional ANCHOR is earlier
with none open. Only work successes and failures are supported in these prefixes.
Verify ledger continuity locally. Creation order alone is not completion order.
"""
import argparse
from contextlib import closing
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit
from audit import require


def plain(path):
    p = Path(path).absolute()
    require(p.is_file() and p.resolve() == p and not p.is_symlink(), "plain file")
    return p


def digest(path):
    p = plain(path)
    def state(s):
        return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns
    before = state(p.stat())
    h = hashlib.sha256()
    with p.open("rb") as stream:
        require(state(os.fstat(stream.fileno())) == before, "file changed")
        for chunk in iter(lambda: stream.read(65536), b""):
            h.update(chunk)
        require(state(os.fstat(stream.fileno())) == before, "file changed")
    require(state(plain(p).stat()) == before, "file replaced")
    return h.hexdigest()


def prefix(path, role, end):
    require(role in audit.ROLES, "role")
    rows = {}
    with closing(sqlite3.connect(plain(path).as_uri()+"?mode=ro", uri=True, timeout=0.25)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        require(db.execute("SELECT role,mode FROM lane WHERE id=1").fetchone()==(role,"live"), "lane")
        query = "SELECT rowid,task,attempt,pin,rule,workkey,receipt FROM tickets ORDER BY rowid LIMIT ?"
        for slot, task, attempt, raw, rule, key, result in db.execute(query, (end,)):
            require(slot == len(rows)+1 and result is not None, "gap or missing receipt")
            pin = audit.task_pin(audit.decode(raw))
            require((pin["role"],pin["purpose"],pin["task"],pin["attempt"]) ==
                    (role,"work",task,attempt), "work identity")
            require(key == audit.fingerprint([pin[k] for k in audit.WORK]), "work mismatch")
            rule = audit.sync_pin(dict(audit.decode(rule),role=role,status="cached"),role,"live")
            r = audit.decode(result)
            require(r["ticket"] == audit.identity(pin,rule,"live") and r["expected"] == rule["options"]
                    and r["result"] in ("success","failure") and re.fullmatch("[0-9a-f]{64}",r["evidence"]),
                    "receipt mismatch")
            rows[slot] = r
    require(len(rows) == end, "incomplete prefix")
    return rows


def inspect(path, role, before, *, anchor=None, open_slot=None, evidence=()):
    closed, failed = before
    require(0 <= failed <= closed, "before counts")
    end = closed+2
    receipts = prefix(path, role, end)
    failures = [i for i,r in receipts.items() if r["result"] == "failure"]
    require(len(failures) == failed+2 and end in failures, "incompatible snapshots")
    candidates = failures[:-1]
    if anchor is not None:
        n, count = anchor
        require(0 <= count <= n <= closed and sum(i <= n for i in candidates) == count,
                "incompatible anchor")
        candidates = [i for i in candidates if i > n]
    if open_slot is not None:
        require(open_slot in candidates, "incompatible open ticket")
        candidates = [open_slot]
    require(candidates, "no candidates")
    hashes = [digest(p) for p in evidence]
    def describe(slot):
        r = receipts[slot]
        return dict(slot=slot, receipt=audit.fingerprint(r), evidence=r["evidence"],
                    report=r.get("report_digest") is not None,
                    matched_files=[i for i,h in enumerate(hashes,1) if h == r["evidence"]])
    last = receipts[end]
    first = []
    for i in candidates:
        r = receipts[i]
        first.append(dict(describe(i), same_input=r["ticket"]["input"] == last["ticket"]["input"],
                          same_work=all(r["ticket"][k] == last["ticket"][k] for k in audit.WORK),
                          same_evidence=r["evidence"] == last["evidence"]))
    return dict(status="unique" if len(first)==1 else "ambiguous", first_candidates=first,
                second=describe(end), files_checked=len(hashes))


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid arguments")


def main():
    p = Parser(description=__doc__, prog="inspect_failures.py", allow_abbrev=False)
    p.add_argument("path", type=Path)
    p.add_argument("--role", choices=audit.ROLES, required=True)
    for flag in ("--before","--anchor"):
        p.add_argument(flag, type=int, nargs=2, metavar=("CLOSED","FAILED"), required=flag=="--before")
    p.add_argument("--open-slot", type=int, help="Independently confirmed creation slot open at BEFORE")
    p.add_argument("--evidence", type=Path, action="append", default=[], help="Local original, repeatable")
    result = inspect(**vars(p.parse_args()))
    print(audit.canonical(result))
    if result["status"] != "unique":
        return 3
    if result["files_checked"] and not (result["first_candidates"][0]["matched_files"] and
                                        result["second"]["matched_files"]):
        return 4
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit("Unverified. Check local arguments, ledger continuity, snapshots and evidence.")
