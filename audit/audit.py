"""Offline management checks. No network, workers, polling, or authority to resume."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
from datetime import datetime

ROLES = ("engine", "review")
MODES = ("live", "replay")
PIN = ("role", "task", "attempt", "goal", "candidate", "criteria", "input", "work", "variant", "basis", "risk", "purpose")
WORK = ("goal", "candidate", "criteria", "input", "work", "variant", "basis")
OPTIONS = {"report": ("brief", "evidence_first", "detailed"),
           "priority": ("user_impact", "counterexample", "integration"),
           "reasoning": ("by_risk", "inherit", "strong_for_decisions")}
LAYOUTS = {"brief": ["conclusion", "next", "evidence", "limits"],
           "evidence_first": ["evidence", "conclusion", "next", "limits"],
           "detailed": ["conclusion", "conditions", "evidence", "limits", "next"]}
SNAPSHOT = {"focus": "install integration delivery latency cost quality evaluation demo evidence other",
            "stage": "started candidate handed_off accepted verified revision blocked completed",
            "next": "build test nominate evaluate revise deliver wait decide none",
            "block": "none dependency budget permission evidence decision other"}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate field")
    return dict(pairs)


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique)


def canonical(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def fingerprint(x):
    return hashlib.sha256(canonical(x).encode()).hexdigest()


def tag(x):
    return isinstance(x, str) and bool(re.fullmatch(r'[\w.+-]{1,128}', x))


def version(x):
    return isinstance(x, str) and bool(re.fullmatch('[0-9a-f]{40}', x)) and x != "0"*40


def snapshot(role, doc):
    # Legacy snapshots contain neither a task ID nor execution receipts.
    result = dict(role=role, rules=None, recovery=None, usage=None, repeated_work=None)
    if doc is None:
        return dict(result, snapshot="missing")
    require(set(doc) == {"role", "reported_at", "event"} and doc["role"] == role, "snapshot identity")
    stamp = datetime.fromisoformat(doc["reported_at"].replace("Z", "+00:00"))
    require(stamp.tzinfo is not None, "snapshot time")
    event = doc["event"]
    require(set(event) == set(SNAPSHOT) and all(event[k] in v.split() for k, v in SNAPSHOT.items()), "event")
    return dict(result, snapshot="reported", event=event, reported_at=doc["reported_at"])


def read_snapshot(folder, role):
    path = folder / (role + ".json")
    try:
        return snapshot(role, decode(path.read_bytes()) if path.exists() else None)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {"snapshot": "invalid"}


def snapshots(current, before=None):
    require(current.is_dir() and (before is None or before.is_dir()), "snapshot directory")
    out = {}
    for role in ROLES:
        new = read_snapshot(current, role)
        out[role] = new
        if before is None:
            continue
        old = read_snapshot(before, role)
        new["change"] = None
        if old["snapshot"] == new["snapshot"] == "reported":
            changed = {k: [old["event"][k], new["event"][k]] for k in SNAPSHOT
                       if old["event"][k] != new["event"][k]}
            new["change"] = changed
    return out


def sync_pin(s, role, mode):
    require(s["role"] == role and version(s["ready"]), "wrong sync identity")
    require(s["status"] in ("unchanged", "cached", "ready_next_task") or
            (mode == "replay" and s["status"] == "offline_copy"), "no validated update")
    opts = s["options"]
    require(set(opts) == set(OPTIONS) and all(opts[k] in v for k, v in OPTIONS.items()), "preferences")
    return {"ready": s["ready"], "options": opts}


def task_pin(ticket):
    pin = {k: ticket[k] for k in PIN}
    require(all(tag(v) for v in pin.values()) and pin["role"] in ROLES, "ticket identity")
    require(pin["risk"] in ("routine", "decision", "unknown"), "risk")
    require(pin["purpose"] in ("work", "replicate", "independent", "control"), "purpose")
    return pin


def checkpoint(data):
    # Short local reference IDs only. No messages, prompts or raw evidence.
    require(set(data) == {"next", "pending", "decision", "evidence"}, "checkpoint")
    require(isinstance(data["pending"], list) and len(data["pending"]) <= 128, "pending")
    require(all(tag(x) for x in [data["next"], data["decision"], data["evidence"], *data["pending"]]), "references")
    return data


def identity(pin, rule, mode):
    return {**pin, "ready": rule["ready"], "mode": mode}


def render(pin, rule, mode, content):
    seq = LAYOUTS[rule["options"]["report"]]
    return {"ticket": identity(pin, rule, mode),
            "sections": [{"kind": k, "value": content[k]} for k in seq]}


def observed(report, pin, rule, mode):
    if report is None:
        return None
    require(report["ticket"] == identity(pin, rule, mode), "wrong delivery or version")
    sections = report["sections"]
    require(all(isinstance(s["value"], str) and s["value"].strip() for s in sections), "empty section")
    seq = [s["kind"] for s in sections]
    return next((k for k, layout in LAYOUTS.items() if layout == seq), "unrecognized")


def diagnosis(item):
    """Approved finding from the current producer, never a guess based on exit codes."""
    allowed = {
        "cause": "policy state ordering routing model context budget capacity timeout permission binding packaging dependency measurement specification environment unavailable unknown",
        "symptom": "missed late extra wrong_user incorrect blocked stale unauthorized regression mismatch incomplete crash cost unknown",
        "basis": "replay trace counterexample comparison verification insufficient",
        "action": "fix revert replace retry investigate accept defer stop unknown",
    }
    require(type(item) is dict and set(item)==set(allowed) and
            all(item[k] in codes.split() for k,codes in allowed.items()), "diagnosis fields")
    require(item["basis"]!="insufficient" or item["cause"]=="unknown","unsupported cause")
    return {k:item[k] for k in allowed}


def priority_check(choice, expected):
    # Only compare the chosen category if the preferred category was actually eligible.
    if choice is None:
        return None
    require(set(choice) == {"tied","selected"}, "dispatch fields")
    tied = choice["tied"]
    require(isinstance(tied, list) and all(v in OPTIONS["priority"] for v in tied)
            and choice["selected"] in tied, "priority evidence")
    if len(set(tied)) < 2 or expected not in tied:
        return None
    return choice["selected"] == expected


def validate_call(c):
    require(set(c) == {"id", "scope", "model", "effort", "input", "output", "arm"}, "usage fields")
    require(tag(c["id"]) and tag(c["arm"]) and c["scope"] in ("development", "product"), "usage identity")
    for key in ("model", "effort"):
        v = c[key]
        require(v is None or isinstance(v, str) and re.fullmatch(r'[\w.:/+ -]{1,100}', v) and v.strip(), "model data")
    for key in ("input", "output"):
        v = c[key]
        require(v is None or type(v) is int and v >= 0, "token count")
    return c


def totals(calls):
    rows = {}
    for scope in ("development", "product"):
        subset = [c for c in calls if c["scope"] == scope]
        if not subset:
            rows[scope] = None
            continue
        complete = [c for c in subset if None not in (c["input"], c["output"])]
        n = sum(c["input"] + c["output"] for c in complete)
        groups = defaultdict(int)
        for c in subset:
            groups[(c["model"], c["effort"], c["arm"])] += 1
        rows[scope] = dict(calls=len(subset), missing=len(subset)-len(complete),
                           input=sum(c["input"] for c in subset) if all(c["input"] is not None for c in subset) else None,
                           output=sum(c["output"] for c in subset) if all(c["output"] is not None for c in subset) else None,
                           known_tokens=n if complete else None, tokens=n if len(subset)==len(complete) else None,
                           routing=[dict(model=m, effort=e, arm=a, calls=k) for (m,e,a),k in groups.items()])
    return rows


def database(path, role, mode):
    require(role in ROLES and mode in MODES, "lane")
    db = sqlite3.connect(path, timeout=0.25)
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS lane(id INTEGER PRIMARY KEY, role TEXT, mode TEXT)")
            db.execute("INSERT OR IGNORE INTO lane VALUES(1,?,?)", (role, mode))
            require(db.execute("SELECT role,mode FROM lane WHERE id=1").fetchone()==(role,mode), "wrong private ledger")
            db.execute("""CREATE TABLE IF NOT EXISTS tickets(
                task TEXT, attempt TEXT, pin TEXT, rule TEXT, state TEXT, seq INTEGER,
                workkey TEXT, receipt TEXT, PRIMARY KEY(task,attempt))""")
            db.execute("CREATE INDEX IF NOT EXISTS work ON tickets(workkey)")
            db.execute("""CREATE TABLE IF NOT EXISTS calls(
                scope TEXT, id TEXT, task TEXT, attempt TEXT, data TEXT, PRIMARY KEY(scope,id))""")
            db.execute("CREATE INDEX IF NOT EXISTS ticket_calls ON calls(task,attempt)")
        return db
    except Exception:
        db.close()
        raise


def observe(path, role, action, event, *, report=None):
    """Optional in-process hook after a trusted local event. Never decides dispatch.

    Caller maps existing local fields. The event must not come from a shared queue.
    For finish, pass an existing computed digest, not a path from the event.
    """
    if not event:
        return None
    try:
        require(action in ("begin", "save", "finish", "restore"), "unsupported hook")
        require(action == "begin" or Path(path).is_file(), "missing ledger")
        db = database(path, role, "live")
        try:
            result = operate(db, action, event, report)
        finally:
            db.close()
        if action == "restore":
            return result
        if result.get("possible_overlap"):
            return {"check": ["overlap"], "prior": result["possible_overlap"]}
        return {"check": result["flags"]} if result.get("flags") else None
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError, OSError, sqlite3.Error):
        return {"status": "unverified"}


def operate(db, action, data, report=None):
    role, mode = db.execute("SELECT role,mode FROM lane WHERE id=1").fetchone()
    if action == "pending":
        return {"role": role, "mode": mode, "open": [
            dict(task=t, attempt=a, seq=n, pinned=decode(rule)["ready"])
            for t,a,n,rule in db.execute("SELECT task,attempt,seq,rule FROM tickets WHERE receipt IS NULL")]}
    if action == "summary":
        receipts = [decode(r[0]) for r in db.execute("SELECT receipt FROM tickets WHERE receipt IS NOT NULL")]
        coverage = {"closed": len(receipts)}
        for scope in ("development", "product"):
            coverage[scope + "_with_records"] = sum(r["usage"][scope] is not None for r in receipts)
        return {"role": role, "mode": mode, "usage_coverage": coverage,
                "open": [list(r) for r in db.execute("SELECT task,attempt FROM tickets WHERE receipt IS NULL")],
                "receipts": receipts, "usage_scope": "recorded_calls_only",
                "usage": totals([decode(r[0]) for r in db.execute("SELECT data FROM calls")])}
    pin = task_pin(data["ticket"])
    require(pin["role"] == role, "role conflict")
    key = (pin["task"], pin["attempt"])
    workkey = fingerprint([pin[k] for k in WORK])
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT pin,rule,state,seq,receipt FROM tickets WHERE task=? AND attempt=?", key).fetchone()
        if action == "begin":
            rule = sync_pin(data["sync"], role, mode)
            state = checkpoint(data["state"])
            if row:
                require(decode(row[0]) == pin and decode(row[1]) == rule
                        and (row[3] > 0 or decode(row[2]) == state), "conflicting retry")
                return {"status": "closed" if row[4] else "already_pinned", "sequence": row[3]}
            active = db.execute("SELECT task,attempt,pin FROM tickets WHERE workkey=? AND receipt IS NULL",
                                (workkey,))
            overlap = next(((t,a) for t,a,p in active if decode(p)["purpose"] == "work"), None
                           ) if pin["purpose"] == "work" else None
            db.execute("INSERT INTO tickets VALUES(?,?,?,?,?,0,?,NULL)",
                       (*key, canonical(pin), canonical(rule), canonical(state), workkey))
            return {"status": "pinned", "ticket": identity(pin, rule, mode), "possible_overlap": overlap}
        require(row and decode(row[0]) == pin, "unknown attempt or changed task")
        rule, state, seq, previous = decode(row[1]), decode(row[2]), row[3], row[4]
        if action == "restore":
            if previous:
                return {"status": "closed", "receipt": decode(previous)}
            ctl = data.get("control", {})
            # Caller supplies a new read of independent authoritative state, never the saved prompt.
            checks = {"rule": ctl.get("pinned") == rule["ready"],
                      "pause": ctl.get("paused") is False, "authority": ctl.get("authorized") is True,
                      "budget": ctl.get("budget_available") is True, "inflight": ctl.get("inflight") is True,
                      "checkpoint": type(ctl.get("seq")) is int and ctl["seq"] == seq,
                      "pending": ctl.get("pending") == state["pending"]}
            conflicts = [k for k, v in checks.items() if not v]
            if conflicts:
                return {"status": "hold", "check": conflicts}
            return {"status": "reconstructed", "sequence": seq, "state": state, "ticket": identity(pin,rule,mode),
                    "options": rule["options"]}
        if action == "save":
            updated = checkpoint(data["state"])
            require(not previous and type(data["seq"]) is int, "closed or invalid sequence")
            if seq == data["seq"] and updated == state:
                return {"status": "unchanged", "sequence": seq}
            require(data["seq"] == seq + 1, "stale or skipped checkpoint")
            db.execute("UPDATE tickets SET state=?,seq=? WHERE task=? AND attempt=?", (canonical(updated),seq+1,*key))
            return {"status": "saved", "sequence": seq+1}
        if action == "render":
            require(not previous, "closed")
            return render(pin, rule, mode, data["content"])
        require(action == "finish", "operation")
        require(type(data["seq"]) is int and seq == data["seq"], "stale receipt")
        result = data["result"]
        require(result in ("success", "failure", "blocked", "cancelled"), "outcome")
        evidence = data["evidence_sha256"]
        require(isinstance(evidence,str) and re.fullmatch("[a-f0-9]{64}",evidence), "evidence digest")
        actual = observed(report, pin, rule, mode)
        choice = data.get("dispatch")
        priority = priority_check(choice, rule["options"]["priority"])
        calls = {}
        for c in data.get("usage", []):
            validate_call(c)
            cid = (c["scope"], c["id"])
            require(calls.setdefault(cid,c) == c, "conflicting call")
        parts = [data["seq"],result,evidence,report,choice,[calls[k] for k in sorted(calls)]]
        # Optional, pre-approved codes. Malformed extras must never prevent a normal close.
        note = None
        if result == "failure" and "diagnosis" in data:
            try:
                note = diagnosis(data["diagnosis"])
            except ValueError:
                pass
            if note:
                parts.append(note)
        signature = fingerprint(parts)
        if previous:
            stored = decode(previous)
            require(stored["signature"] == signature, "closed with different evidence")
            return stored
        for cid, c in calls.items():
            db.execute("INSERT INTO calls VALUES(?,?,?,?,?)", (*cid,*key,canonical(c)))
        history = [decode(r[0]) for r in db.execute(
            "SELECT receipt FROM tickets WHERE workkey=? AND receipt IS NOT NULL", (workkey,))]
        repeats = [h for h in history if h["ticket"]["purpose"] == "work" and h["evidence"] == evidence
                   and h["result"] == result] if pin["purpose"] == "work" else []
        flags = []
        if repeats and result == "success":
            flags.append("check_reuse")
        if len(repeats) >= 2 and result in ("failure","blocked"):
            flags.append("check_retry")
        if pin["risk"] == "decision" and any(c["scope"] == "development" and c["effort"] in
                ("minimal","low") for c in calls.values()):
            flags.append("review_decision_routing")
        if actual and actual != rule["options"]["report"]:
            flags.append("report_mismatch")
        if priority is False:
            flags.append("review_tie_break")
        receipt = dict(ticket=identity(pin,rule,mode), result=result, evidence=evidence,
                       expected=rule["options"], observed_report=actual,
                       priority_match=priority, dispatch=choice,
                       report_match=actual==rule["options"]["report"] if actual else None,
                       report_digest=fingerprint(report) if report else None, signature=signature,
                       usage=totals(list(calls.values())), flags=flags, same_prior=len(repeats))
        if note:
            receipt["diagnosis"] = note
        db.execute("UPDATE tickets SET receipt=? WHERE task=? AND attempt=?", (canonical(receipt), *key))
        return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["snapshots","begin","save","restore","render","finish","pending","summary"])
    parser.add_argument("path", type=Path, help="private SQLite file, or snapshot directory for snapshots")
    parser.add_argument("--role", choices=ROLES)
    parser.add_argument("--mode", choices=MODES, default="replay")
    parser.add_argument("--report", type=Path, help="existing structured delivery, finish only")
    parser.add_argument("--evidence", type=Path, help="local result file, finish only")
    parser.add_argument("--before", type=Path, help="older snapshot directory for comparison")
    args = parser.parse_args()
    if args.action == "snapshots":
        return snapshots(args.path, args.before)
    require(args.role, "role required")
    if args.action != "begin":
        require(args.path.is_file(), "missing ledger")
    data = decode(sys.stdin.buffer.read()) if args.action not in ("summary","pending") else {}
    report = None
    if args.action == "finish":
        require(args.evidence and args.evidence.is_file(), "missing evidence file")
        digest = hashlib.sha256()
        with args.evidence.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                digest.update(chunk)
        if "evidence_sha256" in data:
            require(data["evidence_sha256"] == digest.hexdigest(), "evidence changed")
        data["evidence_sha256"] = digest.hexdigest()
        if args.report:
            report = decode(args.report.read_bytes())
    db = database(args.path, args.role, args.mode)
    try:
        return operate(db, args.action, data, report)
    finally:
        db.close()


if __name__ == "__main__":
    try:
        print(canonical(main()))
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError, OSError, sqlite3.Error):
        print("Audit incomplete. Keep existing work and verify local evidence.", file=sys.stderr)
        sys.exit(2)
