"""Project owner adapter: serialize a closed, aggregate-only record to a fixed PRIVATE progress branch."""
import base64
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit
import native

BRANCH = "ael51-progress"
MAX_BYTES = 24*1024
CATEGORIES = ("lead", *native.CATEGORIES, "unknown")
COUNTS = ("calls", "input", "cached", "output", "reasoning", "total")
CHECKS = ("inactive", "unchanged", "review_required", "unknown", "keep_previous", "local_error")
PRODUCT = ("version", "archive", "sealed", "rule", "attempts", "passed", "result", "finished","direct_links","delivered")
STATUSES = ("completed","failed","aborted","open","unknown")
require = audit.require


def number(v):
    require(type(v) is int and 0 <= v <= 10**15, "invalid amount")
    return v


def option(v, allowed):
    require(v in allowed, "unapproved code")
    return v


def iso(v):
    if v is None:
        return None
    return native.stamp(native.ms(v))


def version(v):
    require(v is None or audit.version(v), "bad revision")
    return v


def stats(row):
    result = {k: number(row[k]) if row[k] is not None else None for k in COUNTS}
    if result["calls"] == 0:
        require(all(result[k] is None for k in COUNTS[1:]), "unknown usage is not zero")
    else:
        require(result["total"] == result["input"]+result["output"]
                and result["output"] >= result["reasoning"] and result["input"] >= result["cached"], "bad meter")
    return result


def read_tickets(path, role, pending=None):
    """Read a trusted standalone ledger without starting a task or guessing a pause."""
    if not path or not path.is_file():
        return None
    require(not path.is_symlink(), "linked ledger")
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=.25)) as conn:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        require(conn.execute("SELECT role,mode FROM lane WHERE id=1").fetchone() == (role,"live"), "wrong ledger")
        rows = conn.execute("SELECT pin,rule,state,seq,receipt FROM tickets ORDER BY rowid")
        result = dict(open=0, closed=0, observed_report=0, report_match=0, reuse_hints=0, retry_hints=0, last_pin=None)
        for pin,rule,state,seq,receipt in rows:
            identity = audit.task_pin(audit.decode(pin))
            require(identity["role"] == role, "ticket role")
            checkpoint=audit.checkpoint(audit.decode(state))
            number(seq)
            key = audit.sync_pin(dict(audit.decode(rule),status="cached",role=role),role,"live")
            result["last_pin"] = key["ready"]
            result["open" if receipt is None else "closed"] += 1
            if receipt is None and pending is not None:
                pending.append(dict(ticket=identity,ready=key["ready"],seq=seq,state=checkpoint))
            if receipt is not None:
                r = audit.decode(receipt)
                require(r["ticket"] == audit.identity(identity,key,"live"), "receipt identity")
                result["observed_report"] += int(type(r.get("report_match")) is bool)
                result["report_match"] += int(r.get("report_match") is True)
                result["reuse_hints"] += int("check_reuse" in r["flags"])
                result["retry_hints"] += int("check_retry" in r["flags"])
    return result


def sha(path):
    require(path.is_file() and path.resolve() == path and path.stat().st_size < 256*1024*1024, "unsafe artifact")
    with path.open("rb") as f:
        h = hashlib.sha256()
        for chunk in iter(lambda:f.read(262144),b""):
            h.update(chunk)
    return h.hexdigest()


def evidence(root, layout, candidate, cache=None, *, identity=None):
    """Only the explicit engine archive, bind and two installation receipts. Never enumerate a review area."""
    name = candidate.name
    match = re.fullmatch(layout["pattern"], name)
    require(match and candidate.parent==root and candidate.resolve()==candidate, "candidate")
    n = number(int(match.group("n")))
    ver = match.group("version")
    require(re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}\.dev\d{1,5}", ver), "version")
    # A repack keeps its distribution version but has a separate receipt namespace.
    # Earlier readers ignore the optional capture and the additional local templates.
    revision = match.groupdict().get("revision") or ""
    if revision:
        require(re.fullmatch(r"r[1-9][0-9]{0,4}",revision), "invalid revision")
        layout = layout.get("revised")
        require(isinstance(layout,dict) and set(layout)=={"bind","result","log","delivery"}
                and all(isinstance(v,str) and "{revision}" in v for v in layout.values()),
                "missing revision layout")
    def local(key, slot=""):
        p = root / layout[key].format(n=n,slot=slot,revision=revision)
        require(p.resolve() == p and p.is_relative_to(root), "outside product evidence")
        return p
    binding = local("bind")
    targets = [candidate, binding]+[local(k,s) for k in ("result","log") for s in "ab"]
    delivery=local("delivery") if "delivery" in layout else None
    if delivery:
        targets.append(delivery)
    def fingerprint():
        facts = []
        for p in targets:
            if p.is_file():
                st = p.stat()
                facts.append([p.name, st.st_size, st.st_mtime_ns, st.st_ino])
            else:
                facts.append(None)
        return audit.fingerprint([revision, [p.relative_to(root).as_posix() for p in targets], facts])
    tag = fingerprint()
    if cache and cache.exists():
        entry = audit.decode(cache.read_bytes())
        if entry["key"] == tag and (identity is None or entry.get("digest")):
            found = clean_product(entry["value"])
            if identity is not None:
                digest = entry["digest"]
                require(re.fullmatch("[a-f0-9]{64}",digest) and digest[:16]==found["archive"], "package identity")
                identity.update(archive=digest,n=n,delivery=delivery,binding=binding)
            return found
    def small(p):
        require(p.stat().st_size < 65536, "oversize receipt")
        return audit.decode(p.read_bytes())
    archive = sha(candidate)
    row = dict(version=ver, archive=archive[:16], sealed=None, rule=None,
               attempts=None, passed=None, result="unbound", finished=None,direct_links=None,delivered=None)
    if binding.is_file():
        data = small(binding)
        if data.get("archive") == archive:
            row["sealed"] = iso(data["at"])
            rules = data["rules"]
            require(rules["role"] == "engine", "incorrect role")
            row["rule"] = version(rules["ready"])
            outcomes = []
            originals=[]
            for slot in "ab":
                p, log = local("result",slot), local("log",slot)
                if not p.exists() or not log.exists():
                    continue
                doc = small(p)
                start, end = iso(doc["started"]), iso(doc["finished"])
                require(doc["slot"] == slot and sha(log) == doc["log"] and type(doc["code"]) is int
                        and row["sealed"] <= start <= end, "mixed installation evidence")
                require((not revision and "archive" not in doc) or doc.get("archive")==archive,
                        "different installation")
                outcomes.append((end,doc["code"] == 0,"archive" in doc))
                originals.append(doc)
            if outcomes:
                row.update(attempts=len(outcomes),passed=sum(x[1] for x in outcomes),finished=max(x[0] for x in outcomes))
                row["direct_links"]=sum(x[2] for x in outcomes)
            row["result"] = ("failed" if any(not x[1] for x in outcomes) else
                             "checks_passed" if len(outcomes)==2 else "incomplete")
            if delivery and delivery.is_file():
                fin=small(delivery)
                require(fin["archive"]==archive and fin["deliveries"]==originals and
                        row["result"]=="checks_passed" and fin["result"]=="local verified" and
                        iso(fin["at"])>=row["finished"], "wrong delivery")
                row["delivered"]=iso(fin["at"])
    require(tag == fingerprint(), "artifact changed")
    if cache:
        native.save(cache, {"key":tag,"value":row,"digest":archive})
    if identity is not None:
        identity.update(archive=archive,n=n,delivery=delivery,binding=binding)
    return row


def current_product(root, layout, cache=None, *, identity=None):
    root = root.resolve(strict=True)
    candidates = []
    for item in root.iterdir():
        m = re.fullmatch(layout["pattern"],item.name)
        if m and item.is_file():
            revision = m.groupdict().get("revision") or ""
            require(not revision or re.fullmatch(r"r[1-9][0-9]{0,4}",revision), "invalid revision")
            candidates.append((int(m.group("n")),int(revision[1:] or "0"),item.stat().st_mtime_ns,item.name,item))
    if not candidates:
        return None
    return evidence(root,layout,max(candidates)[-1],cache,identity=identity)


def clean_product(p):
    if p is None:
        return None
    require(set(p)==set(PRODUCT) and re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}\.dev\d{1,5}", p["version"])
            and re.fullmatch("[0-9a-f]{16}",p["archive"]), "invalid build")
    require(p["attempts"] in (None,1,2) and p["passed"] in (None,0,1,2), "check counts")
    if p["attempts"] is not None:
        require(0 <= number(p["passed"]) <= number(p["attempts"]) and
                number(p["direct_links"])<=p["attempts"], "bad result")
    else:
        require(p["passed"] is None and p["direct_links"] is None, "orphan pass count")
    option(p["result"], ("unbound","incomplete","failed","checks_passed"))
    require((p["result"]=="checks_passed") == (p["passed"]==2), "incorrect success")
    if p["attempts"]:
        require(p["finished"] and p["sealed"] and p["rule"] and
                ((p["result"] == "failed") == (p["passed"] < p["attempts"])), "unlinked result")
    require(p["delivered"] is None or (p["passed"]==2 and iso(p["delivered"])>=iso(p["finished"])), "no verified delivery")
    return dict(p,sealed=iso(p["sealed"]),finished=iso(p["finished"]),delivered=iso(p["delivered"]),rule=version(p["rule"]))


def clean_capture(item, stage):
    """Only aggregate engineering capture coverage, never a score or an independent result."""
    if item is None:
        return None
    require(stage and stage["delivered"] and stage["direct_links"]==2 and
            set(item)=={"archive","at","runs","complete","scenes","matching_input_files"} and
            item["archive"]==stage["archive"], "mixed capture")
    stamp=iso(item["at"])
    require(stamp and stamp>=stage["delivered"] and 0 < number(item["scenes"]) <= 100000
            and 0 <= number(item["complete"]) <= number(item["runs"]) <= 1024 and item["runs"]>0, "capture counts")
    count=item["matching_input_files"]
    require(count is None or number(count)<=2,"comparison size")
    return dict(archive=stage["archive"],at=stamp,runs=item["runs"],complete=item["complete"],scenes=item["scenes"],
                matching_input_files=count)


def clean_regression(item,stage):
    """Already scored engineering data. This only describes the same wheel on old inputs."""
    if item is None:
        return None
    require(stage and stage["delivered"] and stage["direct_links"]==2 and item["archive"]==stage["archive"]
            and set(item)=={"archive","at","scenes","steps","on","off","both_fixed","affected_scenes"},
            "regression fields")
    n,m=number(item["scenes"]),number(item["steps"])
    require(0<n<=m<=100000 and iso(item["at"]),"regression size")
    row=dict(archive=stage["archive"],at=iso(item["at"]),scenes=n,steps=m)
    for key in ("on","off"):
        values={k:number(item[key][k]) for k in ("pass","fail","review","unverified")}
        require(set(item[key])==set(values) and sum(values.values())==m,"regression denominator")
        row[key]=values
    common=number(item["both_fixed"])
    affected=number(item["affected_scenes"])
    require(common<=min(row[k]["fail"] for k in ("on","off")) and affected<=min(common,n)
            and bool(affected)==bool(common),"regression overlap")
    return dict(row,both_fixed=common,affected_scenes=affected)


def compact(view, role, release, *, product=None, ledger=None, program="unknown", preference=None,
            capture=None, regression=None):
    """Build a new fixed-key record, never append raw local dictionaries."""
    option(role,native.LANES)
    require(view["schema"] == 1 and version(release), "schema")
    a = view["lanes"][role]
    require(a["threads"] and a["agents"][0]["parent"] is None, "lead missing")
    leader = a["agents"][0]
    checks = a["checks"]
    last = checks[-1] if checks else None
    ready = next((x for x in reversed(checks) if x["kind"]=="ready"),None)
    last_turn = leader["turns"][-1] if leader["turns"] else None
    dispatch = a["dispatch"]
    created = dispatch["spawn_agent"]
    follow = dispatch["followup_task"]
    labels = {}
    for key, usage in a["models"].items():
        # New model IDs require a local allowlist revision, never export arbitrary strings.
        k = key if re.fullmatch(r"gpt-[1-9](?:\.\d)?(?:-astra|-mini|-codex|-pro)?|o[1-9](?:-mini)?",key) else "unknown"
        u=stats(usage)
        labels[k] = {name:number(labels.get(k,{}).get(name,0)+u[name]) for name in COUNTS}
    levels=(*native.KNOWN_EFFORT,"unknown")
    contexts={option(k,levels):stats(v) for k,v in a["efforts"].items()}
    coordinator = None
    if preference:
        require(preference["role"]==role and preference["release"]==release,"foreign observer")
        coordinator={"ready":version(preference["ready"]),"observed":version(preference.get("observed")),
                     "read":option(preference["status"],("keep_previous","unchanged","ready_next_task","cached")),
                     "program_status":option(preference["program_status"],CHECKS)}
        if coordinator["read"] in ("ready_next_task","cached"):
            coordinator["read"]="validated"
        if coordinator["read"]=="unchanged":
            coordinator["read"]="validated"
    outputs=a.get("coordination_outputs",[])
    meta = a["meter"]
    records = None
    if ledger is not None:
        records = {k:number(ledger[k]) for k in ("open","closed","observed_report","report_match","retry_hints","reuse_hints")}
        records["last_pin"] = version(ledger["last_pin"])
    stage = clean_product(product)
    require(role == "engine" or stage is None, "role separation")
    trial = clean_capture(capture,stage)
    old_batch = clean_regression(regression,stage)
    end = iso(last_turn.get("end") if last_turn else None)
    seen_check=at_stage=adoption=pin_at_check=None
    shown=shown_pair=None
    for event in a.get("observed_boundaries",[]):
        if event["collector"]!=release:
            continue
        at=iso(event["at"])
        if event["kind"]=="observer_check" and at and version(event["pin"]):
            seen_check,pin_at_check=at,version(event["pin"])
        elif event["kind"]=="observer_stage" and at and seen_check and at>seen_check:
            at_stage=at
            adoption=dict(check=seen_check,stage=at_stage,ready=pin_at_check)
        elif event["kind"]=="brief_check" and at and version(event["pin"]):
            shown=at
        elif event["kind"]=="brief_stage" and at and shown and shown==seen_check and at>shown:
            shown_pair=dict(check=shown,stage=at)
    when = max(filter(None,[iso(a["last"]),end,iso(last["at"]) if last else None,seen_check,at_stage,
                            stage and stage["finished"],stage and stage["sealed"],stage and stage["delivered"],
                            trial and trial["at"],old_batch and old_batch["at"]]),default=None)
    require(when and iso(a["first"]), "insufficient activity")
    # A stable observation clock. Re-querying unchanged evidence after six hours must not create a commit.
    lower = native.ms(when) - 6*3600000
    recent = [x for x in a["agents"] if x["parent"] and x["created"] and lower < native.ms(x["created"]) <= native.ms(when)]
    payload = {
        "schema":1,"role":role,"collector":release,"as_of":when,"first_response":iso(a["first"]),
        "last_response":iso(a["last"]),"last_turn":option(last_turn["status"],STATUSES) if last_turn else "unknown",
        "last_turn_end":end,"pause":None,"budget_remaining":None,"product":stage,
        "management":{"output_at":iso(ready["at"]) if ready else None,"output_ready":version(ready["value"]) if ready else None,
                      "role_adopted_collector":release if adoption else None,
                      "role_check_at":seen_check,"role_use_pair":adoption,
                      "brief_check_at":shown,"brief_pair":shown_pair,
                      "last_check":option(last["kind"],("ready","sync_failure")) if last else None,
                      "observer_release":option(program,CHECKS),"coordination_review":coordinator,
                      "last_program_output":option(outputs[-1]["value"],CHECKS) if outputs else None,"tickets":records},
        "dispatch":{
            "spawn_requests":number(created["requests"]), "created":number(created["states"].get("created",0)),
            "linked":number(a["children"]),"followups":number(follow["requests"]),"accepted_followups":number(follow["states"].get("accepted",0)),
            "limit_errors":number(created["states"].get("limit",0)+follow["states"].get("limit",0)),
            "since_spawn_requests":number(created["since_requests"]),
            "since_created":number(created["since_states"].get("created",0)),
            "since_followups":number(follow["since_states"].get("accepted",0)),
            "worker_turns":{k:sum(t["status"]==k for ag in a["agents"] if ag["parent"] for t in ag["turns"]) for k in STATUSES},
            "receipts":number(a["receipt_ms"]["n"]),"p95_ms":None if not a["receipt_ms"]["n"] else number(a["receipt_ms"]["p95"]),
            "peak_turns":number(a["finished_windows"]["peak"]),"union_ms":number(a["finished_windows"]["union_ms"]),
            "peak_children":number(a["worker_windows"]["peak"]),"lead_wait_ms":number(leader["wait"]["union_ms"]),
            "lead_tools":number(leader["tool_requests"]),"lead_nonzero_commands":number(leader["nonzero"]),
            "lead_commands":number(leader["commands"]),"lead_compactions":number(len(leader["compactions"])),
            "last_worker_end":max((iso(t["end"]) for ag in a["agents"] if ag["parent"] for t in ag["turns"] if t["end"]),default=None)
        },
        "development":stats(a["all"]),"lead":stats(leader["usage"]),"after_boundary":stats(a["since"]),
        "from":iso(view["since"]),"product_tokens":None,"subscription_spend":None,
        "trial_capture":trial,"mail_regression":old_batch,
        "model_responses":labels,"context_levels":contexts,
        "creation_levels":{option(k,levels):number(v) for k,v in a["spawn_efforts"].items()},
        "turn_costs":{k:stats(a["by_turn_result"][k]) for k in STATUSES},
        "task_hints":{option(k,CATEGORIES):[number(v["calls"]),number(v["total"]) if v["calls"] else None] for k,v in a["categories"].items()},
        "worker_hints":{k:sum(x["category_hint"]==k for x in a["agents"] if x["parent"]) for k in CATEGORIES if k!="lead"},
        "recent_workers":dict(last_hours=6,linked=number(len(recent)),
                              by_hint={k:sum(x["category_hint"]==k for x in recent) for k in CATEGORIES if k!="lead"}),
        "signals":{k:number(a["hints"][k]) if a["hints"][k] is not None else None for k in
                   ("three_errors","large_repeats","multi_actor","large_fingerprints","identical_after_first")},
        "coverage":{"indexed":number(a["threads"]),**{k:number(meta[k]) for k in ("with_usage","no_detail","snapshot_missing","reconciled","compactions","linked_tokens","snapshot_sum","thread_match")},
                    **{k:number(a["quality"].get(k,0)) for k in ("unparsed","bad_usage","counter_gaps","inherited","dup_usage","foreign","unmatched_receipt","unconfirmed_parent")},
                    **{k:number(view["coverage"][k]) for k in ("missing","partial","detached")}}
    }
    require(all(sum(g["calls"] for g in group.values())==payload["development"]["calls"]
                for group in (labels,contexts,payload["turn_costs"])), "model counts")
    return payload


class Client:
    """Fixed endpoint. gh owns authentication. No auth output or arbitrary upload API."""
    def __init__(self, target):
        require(set(target)=={"name","id"} and re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_-]+",target["name"])
                and re.fullmatch("[0-9]+",target["id"]), "trusted local repository identity required")
        self.repo, self.identifier = target["name"], target["id"]
        self.prefix = "repos/" + self.repo
        self.reads = self.writes = 0

    def call(self, path, body=None):
        cmd = ["gh","api","--hostname","github.com",path]
        if body is not None:
            self.writes += 1
            cmd += ["--method","PUT","--input","-"]
        else:
            self.reads += 1
        proc = subprocess.run(cmd,input=audit.canonical(body).encode() if body else b"",
                capture_output=True,timeout=12,env=dict(os.environ,GH_PROMPT_DISABLED="1",GH_NO_UPDATE_NOTIFIER="1"))
        if proc.returncode and body is None and b"(HTTP 404)" in proc.stderr:
            return None
        require(proc.returncode==0 and len(proc.stdout)<500000,"remote conflict or unavailable")
        return audit.decode(proc.stdout)

    def private(self):
        d = self.call(self.prefix)
        require(d and d.get("private") is True and d.get("visibility")=="private"
                and d.get("full_name")==self.repo and str(d.get("id"))==self.identifier
                and not d.get("archived") and not d.get("fork"),"no verified private destination")

    def get(self, role, ref):
        entry=self.call(self.prefix+"/contents/management/"+role+".metrics.json?ref="+ref)
        if entry is None:
            return None,None
        require(entry.get("type")=="file" and entry.get("encoding")=="base64" and entry["size"]<=MAX_BYTES
                and entry["path"]=="management/"+role+".metrics.json","invalid destination")
        raw=base64.b64decode("".join(entry["content"].split()),validate=True)
        doc=audit.decode(raw)
        require(doc["data"]["role"]==role and doc["data"]["schema"]==1 and version(entry["sha"]),"wrong stream")
        return doc,entry["sha"]


def recover(client, role, pending):
    """Recover an ambiguous PUT only when current and pinned bytes match our exact local intent."""
    client.private()
    doc, oid = client.get(role,BRANCH)
    known = pending.get("confirmed")
    if doc is None:
        require(not known and not pending.get("previous_hash") and not pending.get("put_commit"),
                "previously confirmed file disappeared")
        return None
    if known and known["data_hash"]==audit.fingerprint(doc["data"]) and known["blob"]==oid:
        require(not pending.get("put_commit"),"confirmed write is no longer current")
        return known
    require(pending["document_hash"]==audit.fingerprint(doc) and pending["data_hash"]==audit.fingerprint(doc["data"]),
            "different writer while pending")
    commit=pending.get("put_commit")
    if commit:
        require(version(commit) and pending["put_blob"]==oid,"unexpected pending object")
    else:
        # A timeout during the write itself can leave no receipt. Pin the head before re-reading.
        ref=client.call(client.prefix+"/git/ref/heads/"+BRANCH)
        require(ref["ref"]=="refs/heads/"+BRANCH and ref["object"]["type"]=="commit","branch moved")
        commit=version(ref["object"]["sha"])
        require(commit,"missing readback revision")
    require(client.get(role,commit)==(doc,oid),"recovery readback mismatch")
    require(iso(doc["sent_at"]), "missing send time")
    recovered=dict(role=role, status="verified", commit=commit, blob=oid, synced=doc["sent_at"],
                   data_hash=pending["data_hash"],previous_hash=pending.get("previous_hash"),recovered=True)
    if pending.get("baseline",{}).get("key")==pending["data_hash"]:
        recovered["baseline"]=pending["baseline"]
    return recovered


def publish(client, view, role, release, *, previous_hash=None, previous_blob=None, checkpoint=None, **kwargs):
    """One role per file, optimistic blob precondition, immutable commit read-back, no automatic conflict retry."""
    data=compact(view,role,release,**kwargs)
    cov=data["coverage"]
    require(not any(cov[k] for k in ("missing","detached","partial","bad_usage","unparsed","counter_gaps","unconfirmed_parent"))
            and cov["thread_match"]==cov["with_usage"] and cov["with_usage"]+cov["no_detail"]==cov["indexed"],
            "hold incomplete sample")
    client.private()
    previous,oid=client.get(role,BRANCH)
    require(previous or not previous_hash,"do not recreate a missing tracked stream")
    if previous_blob:
        require(oid==previous_blob,"unconfirmed change to remote object")
    if previous:
        before=previous["data"]
        if data==before:
            return dict(status="unchanged",blob=oid,synced=previous.get("sent_at"))
        require(checkpoint is None or previous_hash, "missing local receipt for an existing stream")
        require(iso(before["as_of"])<=data["as_of"] and before["development"]["calls"]<=data["development"]["calls"]
                and before["coverage"]["indexed"]<=cov["indexed"] and before["first_response"]==data["first_response"]
                and before["from"]==data["from"],"stale or changed scope")
        if before["as_of"]==data["as_of"]:
            require(previous_hash==audit.fingerprint(before) and before["development"]==data["development"],
                    "unobserved decision at same watermark")
        if previous_hash:
            require(previous_hash==audit.fingerprint(before),"different writer")
    doc={"data":data,"sent_at":datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    raw=(json.dumps(doc,indent=2,sort_keys=True,ensure_ascii=True,allow_nan=False)+"\n").encode("ascii")
    require(len(raw)<=MAX_BYTES and b"\\" not in raw and b"://" not in raw,"unexpected export")
    path="management/"+role+".metrics.json"
    body=dict(message="Update verified progress metrics / "+role+" [skip ci]",branch=BRANCH,content=base64.b64encode(raw).decode())
    if oid:
        body["sha"]=oid
    client.private()
    if checkpoint:
        checkpoint(document_hash=audit.fingerprint(doc))
    put=client.call(client.prefix+"/contents/"+path,body)
    commit=version(put["commit"]["sha"])
    require(commit and put["content"]["path"]==path and version(put["content"]["sha"]),"write receipt")
    if checkpoint:
        checkpoint(put_commit=commit,put_blob=put["content"]["sha"])
    check,blob=client.get(role,commit)
    require(check==doc and blob==put["content"]["sha"],"readback mismatch")
    return dict(status="verified",commit=commit,blob=blob,synced=doc["sent_at"])
