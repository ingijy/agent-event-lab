"""Owner-side incremental observations. No prompts, message bodies, reasoning or command text in the index."""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from contextlib import closing

ROOT = Path(__file__).resolve().parent
if __name__ == "__main__" or str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import audit
import policy

VERSION = 1
LANES = ("engine", "review")
FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens")
METRICS = ("input", "cached", "output", "reasoning", "total")
KNOWN_EFFORT = ("low", "minimal", "medium", "high", "xhigh", "persistent", "disabled", "none")
# Only these enums can leave the collector. A task name is a hint, never evidence of adoption.
CATEGORIES = {
    "presentation": "doc|design|layout|readme|film|poster|surface|video|viewer|page|visual",
    "developer": "sdk|developer|visitor|visit|port_|example|consumer|connect|external",
    "runtime": "schedul|latency|stream|parallel|burst|busy|timing|queue|delay|clock|order|batch|concurr",
    "cost": "token|budget|cost|baselin|account|usage|ledger|counts",
    "signals": "device|meter|heat|sensor|temp|source|board|input|ingest|audio|camera|process|hardware",
    "preferences": "phrase|language|pause|scope|mail|speech|quiet|guard|inbox|resume|letter|word|rule|intent",
    "release": "install|package|bundle|zip|build|wheel|compat|release|deploy",
    "measurement": "replay|recheck|check|score|judge|evalu|audit|blind|negative|receipt|oracle|test|counter|verify|trial|fresh|grade|readback|probe",
    "experience": "reader|user|cold|nonexpert|live|desk|ux|use_|demo|interact",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS files(tid TEXT PRIMARY KEY,lane TEXT,parent TEXT,category TEXT,created INTEGER,
    inode TEXT,mtime INTEGER,size INTEGER,pos INTEGER,anchor TEXT,meta TEXT);
CREATE TABLE IF NOT EXISTS usage(rid TEXT PRIMARY KEY,tid TEXT,turn TEXT,ts INTEGER,model TEXT,effort TEXT,
    input INTEGER,cached INTEGER,output INTEGER,reasoning INTEGER,total INTEGER,cum INTEGER);
CREATE INDEX IF NOT EXISTS by_tid ON usage(tid,ts);
CREATE TABLE IF NOT EXISTS turns(tid TEXT,turn TEXT,start INTEGER,end INTEGER,result TEXT,reason TEXT,PRIMARY KEY(tid,turn));
CREATE TABLE IF NOT EXISTS actions(tid TEXT,id TEXT,kind TEXT,ts INTEGER,done INTEGER,state TEXT,aux TEXT,PRIMARY KEY(tid,id));
CREATE INDEX IF NOT EXISTS act_ix ON actions(tid,kind,ts);
CREATE TABLE IF NOT EXISTS marks(tid TEXT,id TEXT,kind TEXT,ts INTEGER,amount INTEGER,value TEXT,PRIMARY KEY(tid,id,kind));
CREATE TABLE IF NOT EXISTS binding(k TEXT PRIMARY KEY, v TEXT);
"""
HEADER = re.compile(rb'^\{"timestamp":"([^"]+)",(?:\"ordinal\":[0-9]+,)?"type":"(\w+)","payload":')
KIND = re.compile(rb'\{"type":"(\w+)"')
ITEM = re.compile(rb'"item":\{"type":"(\w+)"')
ID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
HEX = re.compile(r'[a-f0-9]{40}')
MAX_EVENT = 32 << 20
CAP = 256 << 20
def digest(b):
    return hashlib.sha256(b if isinstance(b, bytes) else str(b).encode()).hexdigest()[:32]


def ms(s):
    d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    audit.require(d.tzinfo is not None, "timezone")
    return int(round(d.timestamp() * 1000))


def stamp(t):
    return dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).isoformat(timespec="milliseconds") if t else None


def effort(x):
    return x if x in KNOWN_EFFORT else "unknown"


def model(x):
    return x if isinstance(x, str) and re.fullmatch(r'(?:gpt-|o[1-9])[a-z0-9.-]{1,50}', x) else "unknown"


def category(path):
    return next((k for k, v in CATEGORIES.items() if re.search(v, str(path).lower().split("/")[-1])), "unknown")


def metadata(home, config):
    """Read a tiny WAL-aware transaction, close before opening any rollouts."""
    roots = config["roots"]
    audit.require(bool(roots) and set(roots) <= set(LANES) and len(set(roots.values())) == len(roots), "distinct authorized owners")
    audit.require(all(ID.fullmatch(x) for x in roots.values()), "invalid identity")
    audit.require(re.fullmatch(r"state_\d+\.sqlite", config["database"]), "unknown index")
    src = (home / config["database"]).resolve(strict=True)
    audit.require(src.parent == home, "unexpected state path")
    found = {}
    with closing(sqlite3.connect(src.as_uri()+"?mode=ro", uri=True, timeout=.2)) as ro:
        ro.execute("PRAGMA query_only=ON")
        ro.execute("BEGIN")
        for lane, root in roots.items():
            batch = [(root, None)]
            while batch:
                tid, parent = batch.pop()
                audit.require(len(found) < 10000 and tid not in found and ID.fullmatch(tid), "ambiguous tree")
                row = ro.execute("SELECT rollout_path,cwd,agent_path,created_at_ms,tokens_used FROM threads WHERE id=?",
                                 (tid,)).fetchone()
                if not row:
                    audit.require(parent is not None, "root absent")
                    found[tid] = (lane, parent, "unknown", 0, None, None)
                    continue
                path, cwd, label, created, tok = row
                if not parent:
                    audit.require(Path(cwd.removeprefix("\\\\?\\")).resolve() == Path(config["project"]).resolve(), "project mismatch")
                found[tid] = (lane, parent, category(label) if parent else "lead", created, path, tok)
                batch.extend((child, tid) for child, in ro.execute(
                    "SELECT child_thread_id FROM thread_spawn_edges WHERE parent_thread_id=?", (tid,)))
    return found


def allowfile(home, path, tid):
    p = Path(path.removeprefix("\\\\?\\")).resolve(strict=True)
    audit.require(p.is_file() and any(p.is_relative_to(home/d) for d in ("sessions", "archived_sessions"))
                  and p.name.startswith("rollout-") and p.name.endswith("-"+tid+".jsonl"), "not a matching rollout")
    return p


def marker(f, pos):
    f.seek(0)
    prefix = f.read(min(pos, 512))
    f.seek(max(pos-1024, 0))
    return digest(prefix + f.read(min(pos, 1024)))


def mark(db, tid, uid, kind, t, amount=1, value=None):
    db.execute("INSERT OR IGNORE INTO marks VALUES(?,?,?,?,?,?)", (tid, uid, kind, t, amount, value))


def valid_usage(u):
    for k in FIELDS:
        if type(u.get(k)) is not int or not 0 <= u[k] < 10**15:
            return False
    return (u["input_tokens"] + u["output_tokens"] == u["total_tokens"] and
            u["cached_input_tokens"] <= u["input_tokens"] and u["reasoning_output_tokens"] <= u["output_tokens"])


def usage(db, tid, p, m, t):
    if p.get("thread_id") != tid:
        m["foreign"] += 1
        return
    u = p.get("usage")
    if not p.get("response_id") or not p.get("turn_id") or not isinstance(u, dict) or not valid_usage(u):
        m["bad_usage"] += 1
        return
    rid = digest(p["response_id"])
    turn = digest(p["turn_id"])
    cum = (p.get("thread_token_usage") or {}).get("total_tokens")
    level = m.get("effort") if turn == m.get("context_turn") else None
    values = (rid, tid, turn, t, model(p.get("model")), effort(level), *(u[k] for k in FIELDS), cum)
    cur = db.execute("INSERT OR IGNORE INTO usage VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", values)
    if not cur.rowcount:
        old = db.execute("SELECT * FROM usage WHERE rid=?", (rid,)).fetchone()
        audit.require(old[1:3] == values[1:3] and old[4] == values[4] and old[6:] == values[6:], "usage collision")
        m["dup_usage"] += 1
        return
    if cum != m["previous"] + u["total_tokens"]:
        m["counter_gaps"] += 1
    m["previous"] = cum if type(cum) is int else 0
    m["last_usage"] = [rid, t, u["total_tokens"]]
    m["snapped"] = False


def has_work(v):
    w=v.get("work")
    return (isinstance(w,dict) and set(w)=={"pair","next","quality","cost"}
            and all(type(x) is str and 0<len(x)<=256 for x in w.values()))


def idea_rows(rows, *, full=False):
    """Bounded display data only. No links, markup, paths or command fields."""
    audit.require(type(rows) is list and len(rows)<=4, "reference count")
    previous=0
    for row in rows:
        keys={"n","summary","detail"} if full else {"n","summary"}
        audit.require(type(row) is dict and set(row)==keys and type(row["n"]) is int
                      and previous<row["n"]<=999999999, "reference sequence")
        previous=row["n"]
        for field in keys-{"n"}:
            s=row[field]
            audit.require(type(s) is str and 0<len(s)<=(72 if field=="summary" else 1200)
                          and s==s.strip() and re.fullmatch(
                          r"[一-鿿A-Za-z0-9 ，。？！、（）“”《》·…—％%＋×→]+",s), "reference text")
    return rows


def idea_label(lane):
    return f"仅供参考，可忽略或推翻，无需执行或回复。正文按需见本侧 {lane}/ideas.json"


def observer_output(db,tid,lane,item,t,uid):
    """Narrow evidence of CLI use by this root. A matching JSON line alone is insufficient."""
    raw=item.get("aggregated_output")
    cmd=item.get("command")
    cwd=item.get("cwd")
    if (type(item.get("exit_code")) is not int or item["exit_code"]!=0 or not isinstance(cmd,list)
            or not all(isinstance(x,str) for x in cmd) or not isinstance(cwd,str)
            or not isinstance(raw,str) or len(raw)>2048 or '"collector"' not in raw):
        return
    try:
        v=audit.decode(raw)
        if not isinstance(v,dict) or v.get("role")!=lane or not audit.version(v.get("collector")):
            return
        install=ROOT.parent.parent
        if ROOT.parent.name!="versions" or not install.is_absolute():
            return
        # Desktop may serialize cwd as a file URI. Compare to the canonical
        # representation generated locally, without following an input URI.
        if cwd!=install.as_uri() and Path(cwd.removeprefix("\\\\?\\"))!=install:
            return
        # Fixed invocation in the documented installation. Ignore scripts, pipelines and echoed results.
        if len(cmd)==3 and Path(cmd[0]).name.lower() in ("powershell.exe","pwsh.exe","pwsh","powershell") and cmd[1].lower()=="-command":
            cmd=cmd[2].strip().split()
        if cmd[:6]!=["python","-I","-B","-S","-X","utf8"] or len(cmd)!=12:
            return
        if cmd[6]!="guardian.py" or cmd[8:]!=["--root",".","--role",lane]:
            return
        op=cmd[7]
        if op=="check" and v.get("scope")=="preferences_only" and v.get("base"):
            audit.require(audit.version(v["base"]),"base")
            pin=audit.sync_pin(v,lane,"live")["ready"]
        elif op=="stage" and v.get("status") in ("cached","unchanged","verified"):
            pin=None
        else:
            return
        mark(db,tid,uid,"observer_"+op,t,value=json.dumps([v["collector"],pin]))
        if (op=="check" and audit.version(v.get("observed")) and type(v.get("routine")) is str
                and v["routine"] in policy.FOCUS and v.get("focus")==policy.FOCUS[v["routine"]]):
            mark(db,tid,uid,"routine_check",t,value=json.dumps([v["collector"],v["observed"],v["routine"]]))
        if has_work(v):
            mark(db,tid,uid,"brief_"+op,t,value=json.dumps([v["collector"],pin]))
        ref=v.get("optional_reference")
        if ((op=="check" or v["status"]=="verified" or
             (lane=="engine" and v.get("version_reference") is True)) and type(ref) is dict
                and set(ref)=={"label","items"} and ref["label"]==idea_label(lane)):
            ids=[r["n"] for r in idea_rows(ref["items"])]
            if ids:
                mark(db,tid,uid,"idea_stage",t,value=json.dumps([v["collector"],ids]))
    except (ValueError,KeyError,TypeError,AttributeError,RecursionError):
        return


def sync_output(db, tid, lane, item, t, uid):
    # Only exact, small program receipts from successful commands. Never store output.
    out = item.get("aggregated_output") or ""
    if not isinstance(out, str) or len(out) > 8192 or '"ready"' not in out:
        return
    for s in out.splitlines():
        if not s.startswith("{") or len(s) > 1600:
            continue
        try:
            v = audit.decode(s)
            if not isinstance(v, dict) or not {"base", "ready", "options", "role", "status"} <= v.keys():
                continue
            if "work" in v:
                # The optional, local work brief is neither a preference nor an event to store.
                if not audit.version(v.get("collector")) or v.get("scope")!="preferences_only" or not has_work(v):
                    continue
                v.pop("work")
            if "optional_reference" in v:
                ref=v.pop("optional_reference")
                if (not audit.version(v.get("collector")) or v.get("scope")!="preferences_only"
                        or type(ref) is not dict or set(ref)!={"label","items"}
                        or ref["label"]!=idea_label(lane) or not idea_rows(ref["items"])):
                    continue
            if v.keys() - {"base", "observed", "ready", "options", "role", "status", "cached", "program_status", "behavior_changed", "scope", "reason","collector"}:
                continue
            if v["role"] != lane or not audit.version(v["base"]):
                continue
            if v["status"] in ("keep_previous", "review_required"):
                mark(db, tid, uid, "sync_failure", t, value=v["status"])
            elif item.get("exit_code") == 0:
                pin = audit.sync_pin(v, lane, "live")
                mark(db, tid, uid, "ready", t, value=pin["ready"])
            if v.get("program_status") in ("review_required","unchanged","unknown"):
                mark(db, tid, uid, "coordination_review", t, value=v["program_status"])
        except (ValueError, KeyError, TypeError, AttributeError):
            continue


EDIT_HINTS = {
    "tests": ("test","tests","spec","unittest"),
    "dataset": ("dataset","datasets","fixtures","corpus","cases","scenarios","samples"),
    "scoring": ("scorer","score","judge","grader","oracle","rubric"),
    "replay": ("replay","runner","benchmark","eval","evaluation"),
    "integration": ("adapter","sdk","connector","ingest"),
    "timing": ("queue","stream","clock","scheduler","latency"),
    "delivery": ("notify","notification","delivery","inbox","mail"),
    "preferences": ("preferences","preference","permission","policy","intent"),
    "package": ("release","build","bundle","pyproject","setup","package"),
}
EDIT_GROUPS = (*EDIT_HINTS, "docs", "code", "other", "mixed", "unknown")
EDIT_OPS = ("add","update","delete","mixed","unknown")


def edit_hint(changes):
    """One event counts once. Only inspect bounded names already in the event, never open them."""
    # Some native writers emit {path: {type, ...}}. Never use content, diffs or move destinations.
    if type(changes) is dict and 1 <= len(changes) <= 128:
        changes=[{"path":path,"kind":detail.get("type")} if type(detail) is dict else None
                 for path,detail in changes.items()]
    if type(changes) is not list or not 1 <= len(changes) <= 128:
        return "unknown:unknown"
    groups,ops=set(),set()
    for entry in changes:
        if type(entry) is not dict:
            return "unknown:unknown"
        op=entry.get("kind")
        if type(op) is dict:
            op=op.get("type")
        ops.add(op if op in EDIT_OPS[:3] else "unknown")
        path=entry.get("path")
        if type(path) is not str or not path or len(path)>2048:
            groups.add("unknown")
            continue
        name=re.split(r"[/\\]",path)[-1].lower()
        if name.endswith((".md",".rst",".txt")):
            groups.add("docs")
            continue
        words=set(re.split("[^a-z0-9]+",name))
        fallback="code" if name.endswith((".py",".js",".ts",".rs",".go",".tsx")) else "other"
        groups.add(next((key for key,terms in EDIT_HINTS.items() if words.intersection(terms)),fallback))
    return (next(iter(groups)) if len(groups)==1 else "mixed")+":"+(next(iter(ops)) if len(ops)==1 else "mixed")


# Closed operation categories. Never export or retain a command, filename, argument or tool output.
OPERATIONS=("lookup","test","replay","package","git","script","other")


def operation_hint(description):
    """Classify the first recognizable invocation only. Running a check is not a passing result."""
    if (type(description) is not list or not 1<=len(description)<=128
            or any(type(v) is not str for v in description)):
        return "other"
    exe=re.split(r"[/\\]",description[0][:1024])[-1].lower()
    if exe in ("powershell","powershell.exe","pwsh","pwsh.exe"):
        if len(description)!=3 or description[1].lower()!="-command":
            return "other"
        line=description[2][:4096].lstrip()
        line=re.sub(r"^\[Console\]::OutputEncoding\s*=[^\r\n;]{0,100}[\r\n;]+\s*","",line,flags=re.I)
    else:
        line=" ".join([exe]+[arg[:256] for arg in description[1:19]])
    # Do not search arbitrary script bodies, quoted messages or output for action words.
    first=re.split(r"[\r\n;|]",line,1)[0].strip().lower()
    parts=first.split()
    if not parts:
        return "other"
    name=parts[0].removesuffix(".exe")
    if name in ("get-content","get-childitem","get-item","select-string","rg","cat","type","get-filehash",
                "test-path","measure-object","get-location","findstr","ls","dir","git-ls-files"):
        return "lookup"
    if name=="git":
        return "git"
    if name in ("pytest","ctest"):
        return "test"
    if name in ("compress-archive","expand-archive","tar","7z"):
        return "package"
    if name not in ("python","python3","py","python3.10","python3.11","python3.12"):
        return "other"
    if "-c" in parts or "-" in parts:
        return "script"
    if "-m" in parts:
        i=parts.index("-m")+1
        module=parts[i] if i<len(parts) else ""
        if module in ("unittest","pytest","doctest","compileall","py_compile"):
            return "test"
        if module in ("build","pip","zipfile","venv"):
            return "package"
        return "script"
    script=next((re.split(r"[/\\]",x)[-1] for x in parts[1:] if x.endswith(".py")),"")
    if "--replay" in parts or script.startswith(("replay_","回放","复播")):
        return "replay"
    if "--verify" in parts or script.startswith(("test_","verify_","验装","复验","核对","校验")):
        return "test"
    if script.startswith(("build_","打包","封包","制包")):
        return "package"
    return "script"


def completed(db, tid, lane, p, t, lead):
    if p.get("thread_id") != tid:
        return
    item = p["item"]
    kind = item["type"]
    uid = digest(item.get("id") or (kind, t))
    begin = p.get("started_at_ms") or t
    end = p.get("completed_at_ms") or t
    if kind == "SubAgentActivity":
        sub = item.get("agent_thread_id")
        if ID.fullmatch(sub or "") and item.get("kind") in ("started","completed","interacted","failed","interrupted"):
            meta = [sub, model(item.get("model")), effort(item.get("reasoning_effort"))]
            mark(db, tid, uid, "child_"+item["kind"], end, value=json.dumps(meta))
    elif kind == "ContextCompaction":
        mark(db, tid, uid, "compact_span", end, max(0, end-begin))
    elif kind == "CommandExecution":
        rc = item.get("exit_code")
        # Stable equality signal, not a copy of shell arguments. Nothing is re-executed.
        desc = item.get("command") or []
        sig = digest(audit.canonical([item.get("cwd"), desc]))
        shape = "read" if re.search(r"Get-Content|Select-String|\brg\b|read_text\(", str(desc), re.I) else "cmd"
        n = len(item.get("aggregated_output") or "")
        # Compare only large read-like results inside the engineering scope.
        out_hash = digest(item["aggregated_output"]) if lane=="engine" and shape=="read" and n>=8000 else None
        data = [sig, shape, n, rc if type(rc) is int else None, out_hash]
        mark(db, tid, uid, "command", end, max(0, end-begin), json.dumps(data))
        mark(db, tid, uid, "operation_class", end, value=operation_hint(desc))
        if lead:
            sync_output(db, tid, lane, item, end, uid)
            observer_output(db,tid,lane,item,end,uid)
    elif kind == "FileChange":
        ok=item.get("status")=="completed"
        mark(db, tid, uid, "file_change", end, int(ok), edit_hint(item.get("changes")) if ok else None)


def action(db, tid, p, t):
    name = p.get("name")
    if name not in ("exec","wait","sleep","spawn_agent","followup_task","wait_agent","list_agents","send_message","interrupt_agent"):
        name = "other"
    extra = None
    if name in ("spawn_agent","followup_task"):
        a = json.loads(p["arguments"])
        # Ignore message. Retain no task names or target IDs in exports.
        extra = json.dumps([digest(str(a.get("task_name", a.get("target", ""))).split("/")[-1]),
                            "model" in a, "reasoning_effort" in a, a.get("fork_turns") == "none"])
    db.execute("INSERT OR IGNORE INTO actions VALUES(?,?,?,?,NULL,NULL,?)", (tid, digest(p["call_id"]), name, t, extra))


def footprint(line, t, meta):
    """Bounded aggregate only. Do not retain text, images, identifiers, paths or fingerprints."""
    info = meta.setdefault("returns_v1", dict(first=t, frames=0, images=0, with_images=0,
                           text_chars=0, large_text=0, truncated=0, text_unknown=0))
    info["frames"] += 1
    images = line.count(b'"type":"input_image"')
    info["images"] += images
    info["with_images"] += int(bool(images))
    if images or len(line) > 256 * 1024:
        info["text_unknown"] += 1
        return
    try:
        raw = json.loads(line)["payload"]["output"]
        if isinstance(raw, str):
            parts = [raw]
        elif isinstance(raw, list) and all(isinstance(x,dict) and x.get("type") in ("text","input_text")
                                           and isinstance(x.get("text"),str) for x in raw):
            parts = [x["text"] for x in raw]
        else:
            info["text_unknown"] += 1
            return
        chars = sum(map(len,parts))
        info["text_chars"] += chars
        info["large_text"] += int(chars >= 8000)
        info["truncated"] += int(any("Warning: truncated output" in s[:250] for s in parts))
    except (ValueError, KeyError, TypeError, RecursionError):
        info["text_unknown"] += 1


def result(db, tid, line, t, meta=None):
    # Account for size only. Extract state for short, structured spawn acknowledgements.
    key = re.search(rb'"call_id":"([^"]+)"', line[:512])
    if not key:
        return
    uid = digest(key[1])
    found = db.execute("SELECT kind FROM actions WHERE tid=? AND id=?", (tid, uid)).fetchone()
    if not found:
        return
    state = "returned"
    if found[0] in ("spawn_agent", "followup_task") and len(line) < 4096:
        x = json.loads(line)["payload"].get("output")
        if isinstance(x, list):
            x = (x or [{}])[0].get("text","")
        s = str(x)
        if found[0] == "spawn_agent" and re.fullmatch(r'\s*\{\s*"task_name"\s*:\s*"/[\w/-]+"\s*\}\s*', s):
            state = "created"
        elif found[0] == "followup_task" and s == "":
            state = "accepted"
        elif re.fullmatch(r"[\w-]+ [\w-]+ failed: agent thread limit reached", s, re.I):
            state = "limit"
        elif re.fullmatch(r"agent [\w-]+ \x60[^\r\n\x60]+\x60 already exists", s, re.I):
            state = "rejected"
    updated=db.execute("UPDATE actions SET done=?,state=? WHERE tid=? AND id=? AND done IS NULL", (t, state, tid, uid))
    if updated.rowcount and meta is not None and found[0] in ("exec","wait"):
        footprint(line,t,meta)


def parse(db, tid, lane, parent, line, m):
    head = HEADER.match(line)
    if not head:
        m["unparsed"] += 1
        return
    top = head[2]
    k = top
    if top in (b"response_item", b"event_msg"):
        sub = KIND.match(line, head.end())
        if not sub:
            return
        k = sub[1]
    if k == b"item_completed":
        what = ITEM.search(line[:450])
        if not what or what[1] not in (b"CommandExecution", b"SubAgentActivity", b"FileChange", b"ContextCompaction"):
            return
    elif k not in (b"session_meta", b"task_started", b"turn_context", b"thread_settings_applied", b"task_complete",
                    b"task_failed", b"turn_aborted", b"token_count", b"token_usage_record", b"compacted",
                    b"function_call", b"custom_tool_call", b"function_call_output", b"custom_tool_call_output"):
        return
    t = ms(head[1].decode())
    if k == b"session_meta":
        # An inherited prefix can contain a parent's complete history.
        p = json.loads(line)["payload"]
        if p["id"] != tid:
            m["inherited"] += 1
            m["active"] = False
            return
        audit.require(p.get("parent_thread_id") == parent, "parent mismatch")
        m["active"] = True
        m["identified"] = True
        return
    if k == b"thread_settings_applied":
        p = json.loads(line)["payload"]
        m["active"] = p.get("thread_id") == tid
        if not m["active"]:
            m.pop("tentative",None)
        return
    if k == b"token_usage_record":
        p = json.loads(line)["payload"]
        if p.get("thread_id")==tid and m.get("identified"):
            # A fork may restore the local context just before the first own settings item.
            # Promote only if the *child's* usage confirms the same turn, never the inherited prefix.
            tentative=m.pop("tentative",None)
            if tentative and tentative["turn"]==digest(p.get("turn_id")) and tentative.get("effort"):
                db.execute("INSERT OR IGNORE INTO turns VALUES(?,?,?,NULL,'open',NULL)",(tid,tentative["turn"],tentative["at"]))
                m["context_turn"],m["effort"]=tentative["turn"],tentative["effort"]
                mark(db,tid,str(tentative["at"]),"context",tentative["at"],value=m["effort"])
            m["active"]=True
        usage(db, tid, p, m, t)
        return
    if not m["active"]:
        if k in (b"task_started",b"turn_context"):
            p=json.loads(line)["payload"]
            token=digest(p.get("turn_id"))
            if k==b"task_started":
                m["tentative"]=dict(turn=token,at=t)
            elif m.get("tentative",{}).get("turn")==token:
                m["tentative"]["effort"]=effort(p.get("effort"))
        return
    if k == b"compacted":
        mark(db, tid, str(t), "compacted", t)
        last = m.get("last_usage")
        if last and 0 <= t-last[1] < 3000 and not m.get("snapped"):
            mark(db, tid, last[0], "near_compaction", last[1], last[2])
        return
    if k in (b"function_call_output", b"custom_tool_call_output"):
        result(db, tid, line, t, m)
        return
    p = json.loads(line)["payload"]
    turn = digest(p.get("turn_id"))
    if k == b"turn_context":
        m["context_turn"] = turn
        m["effort"] = effort(p.get("effort"))
        mark(db, tid, str(t), "context", t, value=m["effort"])
    elif k == b"task_started":
        m.pop("tentative",None)
        db.execute("INSERT OR IGNORE INTO turns VALUES(?,?,?,NULL,'open',NULL)", (tid, turn, t))
    elif k in (b"task_complete", b"turn_aborted", b"task_failed"):
        # Short-lived forks can end before a usage record. Only promote a matching
        # pending start after this thread has become active; keep missing usage null.
        pending = m.pop("tentative",None)
        if pending and pending.get("turn")==turn and p.get("turn_id") and m.get("identified"):
            db.execute("INSERT OR IGNORE INTO turns VALUES(?,?,?,NULL,'open',NULL)", (tid,turn,pending["at"]))
        err = p.get("error") or {}
        why = err.get("codex_error_info") if isinstance(err, dict) else None
        reason = "quota" if why == "usage_limit_exceeded" else "other" if err else None
        status = "aborted" if k == b"turn_aborted" else "failed" if err or k == b"task_failed" else "completed"
        db.execute("UPDATE turns SET end=?,result=?,reason=? WHERE tid=? AND turn=? AND end IS NULL",
                   (t, status, reason, tid, turn))
    elif k == b"token_count" and p.get("info"):
        info = p["info"]
        m["snapshot"] = (info.get("total_token_usage") or {}).get("total_tokens")
        if (info.get("last_token_usage") or {}).get("total_tokens") == (m.get("last_usage") or [0,0,None])[2]:
            m["snapped"] = True
    elif k == b"item_completed":
        completed(db, tid, lane, p, t, not parent)
    elif k in (b"function_call", b"custom_tool_call"):
        action(db, tid, p, t)


def stream(db, tid, lane, parent, category_name, created, path, stats):
    st = path.stat()
    inode = str(st.st_ino)
    old = db.execute("SELECT * FROM files WHERE tid=?", (tid,)).fetchone()
    if old and old[1:3] != (lane, parent):
        raise ValueError("identity changed")
    if old and old[5:8] == (inode, st.st_mtime_ns, st.st_size) and old[8] == st.st_size:
        return
    pos = 0
    m = dict(identified=False, active=False, foreign=0, inherited=0, counter_gaps=0, bad_usage=0,
             dup_usage=0, previous=0, unparsed=0)
    with open(path, "rb") as f:
        if old:
            if (old[8] <= st.st_size and old[9] == marker(f, old[8]) and inode == old[5]
                    and (st.st_size != old[7] or st.st_mtime_ns == old[6])):
                pos = old[8]
                m = json.loads(old[10])
            else:
                # Re-read this stream only. Keep the old generation if any earlier call would be lost.
                stats["rotations"] += 1
                db.execute("SAVEPOINT rotation")
                db.execute("CREATE TEMP TABLE IF NOT EXISTS earlier AS SELECT * FROM usage LIMIT 0")
                db.execute("DELETE FROM earlier")
                db.execute("INSERT INTO earlier SELECT * FROM usage WHERE tid=?", (tid,))
                for table in ("turns", "usage", "marks", "actions"):
                    db.execute("DELETE FROM "+table+" WHERE tid=?", (tid,))
        reset = bool(old and not pos and old[8] > 0)
        f.seek(pos)
        while pos < st.st_size:
            line = f.readline(min(st.st_size-pos, MAX_EVENT+1))
            audit.require(len(line) <= MAX_EVENT, "oversize event")
            if not line.endswith(b"\n"):
                stats["partial"] += 1
                break
            if not pos:
                audit.require(b'"type":"session_meta"' in line[:130], "missing identity")
            parse(db, tid, lane, parent, line, m)
            if not pos:
                audit.require(m["identified"], "wrong stream")
            pos += len(line)
            stats["bytes"] += len(line)
        audit.require(m["identified"], "missing header")
        if reset:
            missing = db.execute("""SELECT count(*) FROM
                 (SELECT * FROM earlier EXCEPT SELECT * FROM usage WHERE tid=?)""",(tid,)).fetchone()[0]
            audit.require(not missing and pos >= old[8] and not m["unparsed"], "truncation: retain previous evidence")
            db.execute("RELEASE rotation")
        anchor = marker(f, pos)
    now = path.stat()
    audit.require(now.st_ino == st.st_ino and now.st_size >= st.st_size, "changed during read")
    audit.require(now.st_size != st.st_size or now.st_mtime_ns == st.st_mtime_ns, "replaced during scan")
    db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?,?,?,?,?,?)",
               (tid, lane, parent, category_name, created, inode, st.st_mtime_ns, st.st_size, pos, anchor, audit.canonical(m)))
    stats["streams"] += 1


def scan(home, cfg, db):
    home = home.resolve(strict=True)
    nodes = metadata(home, cfg)
    signature = audit.fingerprint([VERSION, str(home), cfg])
    stats = dict(bytes=0, streams=0, nodes=len(nodes), rotations=0, partial=0, missing=0)
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute("INSERT OR IGNORE INTO binding VALUES('identity',?)", (signature,))
        audit.require(db.execute("SELECT v FROM binding WHERE k='identity'").fetchone() == (signature,), "other scope")
        for tid, (lane, parent, cat, created, path, tok) in nodes.items():
            if path is None:
                stats["missing"] += 1
                continue
            try:
                path = allowfile(home, path, tid)
            except FileNotFoundError:
                stats["missing"] += 1
                continue
            stream(db, tid, lane, parent, cat, created, path, stats)
        stats["detached"] = sum(1 for tid, in db.execute("SELECT tid FROM files") if tid not in nodes)
        reserved = db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
        audit.require(reserved < CAP, "rotate index offline at size limit")
        db.commit()
    except Exception:
        db.rollback()
        raise
    return stats, nodes


def initialize(path):
    audit.require(not path.is_symlink(), "linked index")
    db = sqlite3.connect(path, timeout=.25)
    db.execute("PRAGMA temp_store=MEMORY")
    db.execute("PRAGMA cache_size=-6144")
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='binding'").fetchone():
        audit.require(not db.execute("SELECT 1 FROM sqlite_master").fetchone(), "foreign database")
        db.executescript(SCHEMA)
    return db


def save(path, data):
    raw = (json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
    if path.exists() and path.read_bytes() == raw:
        return False
    tmp = path.with_name(path.name+"."+os.urandom(6).hex()+".part")
    with open(tmp, "xb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return True


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("--config", type=Path, required=True)
    a.add_argument("--state", type=Path, required=True)
    a.add_argument("--rebuild-view", action="store_true")
    arg = a.parse_args()
    start = time.perf_counter()
    cpu = time.process_time()
    cfg = audit.decode(arg.config.read_bytes())
    home = Path(os.environ.get("CODEX_HOME", Path.home()/".codex")).resolve(strict=True)
    state = arg.state.resolve()
    audit.require(not state.is_relative_to(ROOT.parent) and not state.is_relative_to(home), "separate state required")
    state.mkdir(parents=True, exist_ok=True)
    dest = state/"index.sqlite3"
    with closing(initialize(dest)) as db:
        stats, nodes = scan(home, cfg, db)
        report = state/"observed.json"
        flags = {k:stats[k] for k in ("partial","missing","detached")}
        old_flags = db.execute("SELECT v FROM binding WHERE k='exported'").fetchone()
        change = audit.fingerprint([flags, [(k, n[-1]) for k,n in sorted(nodes.items())],
                                    db.execute("SELECT count(*),sum(pos),sum(mtime/1000000) FROM files").fetchone()])
        if arg.rebuild_view or not report.is_file() or old_flags != (change,):
            import measures
            data = measures.summarize(db, nodes, ms(cfg["since"]))
            data["coverage"] = flags
            with db:
                db.execute("BEGIN IMMEDIATE")
                verify = db.execute("SELECT count(*),sum(pos),sum(mtime/1000000) FROM files").fetchone()
                audit.require(change == audit.fingerprint([flags, [(k,n[-1]) for k,n in sorted(nodes.items())], verify]), "newer writer")
                stats["wrote"] = save(report, data)
                db.execute("INSERT OR REPLACE INTO binding VALUES('exported',?)", (change,))
        else:
            stats["wrote"] = False
    stats.update(cpu_s=round(time.process_time()-cpu,4), seconds=round(time.perf_counter()-start,4),
                 index_bytes=dest.stat().st_size, view_bytes=report.stat().st_size)
    print(json.dumps(stats))


if __name__ == "__main__":
    main()
