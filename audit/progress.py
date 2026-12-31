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
import policy

BRANCH = "ael51-progress"
MAX_BYTES = 24*1024
CATEGORIES = ("lead", *native.CATEGORIES, "unknown")
COUNTS = ("calls", "input", "cached", "output", "reasoning", "total")
CHECKS = ("inactive", "unchanged", "review_required", "unknown", "keep_previous", "local_error")
PRODUCT = ("version", "archive", "sealed", "rule", "attempts", "passed", "result", "finished","direct_links","delivered")
STATUSES = ("completed","failed","aborted","open","unknown")
PURPOSES = ("work","replicate","independent","control")
OUTCOMES = ("success","failure","blocked","cancelled")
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


def read_tickets(path, role, pending=None, *, report_match=None, failure_rows=None):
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
        result["outcomes"]={}
        for slot,(pin,rule,state,seq,receipt) in enumerate(rows,1):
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
                if r.get("result") in OUTCOMES:
                    counts=result["outcomes"].setdefault(identity["purpose"],{})
                    counts[r["result"]]=counts.get(r["result"],0)+1
                if report_match is not None and "digest" in report_match and r.get("report_digest")==report_match["digest"]:
                    report_match["confirmed"]=True
                if failure_rows is not None and r.get("result")=="failure":
                    # Local only. Never export keys, digests, names or report bodies.
                    failure_rows.append((slot,r))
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
                facts.append([p.name, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino])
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
                identity.update(candidate=candidate,archive=digest,first_install=entry.get('first_install'),n=n,delivery=delivery,binding=binding)
            return found
    def small(p):
        require(p.stat().st_size < 65536, "oversize receipt")
        return audit.decode(p.read_bytes())
    archive = sha(candidate)
    first_install=None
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
                first_install=min(first_install,start) if first_install else start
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
        native.save(cache, {"key":tag,"value":row,"digest":archive,"first_install":first_install})
    if identity is not None:
        identity.update(candidate=candidate,archive=archive,first_install=first_install,n=n,delivery=delivery,binding=binding)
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


def transitions(old,new):
    """A switch-level regression is visible even if the total pass count increases."""
    if not (old and new and old["scope"]==new["scope"] and re.fullmatch(r"[0-9a-f]{64}",new["scope"])):
        return None
    require(len(old["marks"])==len(new["marks"])==2,"switch count")
    result={}
    for mode,left,right in zip(("on","off"),old["marks"],new["marks"]):
        require(len(left)==len(right) and re.fullmatch("[pfru]{1,2048}",left)
                and re.fullmatch("[pfru]{1,2048}",right),"marks")
        result[mode]=dict(steps=len(left),fixed=sum(a=="f" and b=="p" for a,b in zip(left,right)),
                          lost=sum(a=="p" and b!="p" for a,b in zip(left,right)),
                          new_fail=sum(a!="f" and b=="f" for a,b in zip(left,right)),
                          unresolved=sum(b in "ru" for b in right))
    return result


def meter(row):
    result=stats(row)
    require(result["calls"]>0 and result["total"]>0,"empty sample")
    return dict(result,uncached=result["input"]-result["cached"])


def savings(a,b):
    # Do not add the reasoning subset twice. A negative value is an increase.
    saved={k:a[k]-b[k] for k in ("input","cached","uncached","output","total")}
    saved["percent"]=round(100*saved["total"]/a["total"],2)
    return saved


def period(row):
    start,check,through=map(iso,(row["start"],row["check"],row["through"]))
    require(start and start<=check<through,"period order")
    usage,after=meter(row["usage"]),meter(row["after_check"])
    counts={k:number(row[k]) for k in ("children","commands","failed_commands","retry_after_failure","large_reads")}
    same=None if row["identical_large"] is None else number(row["identical_large"])
    require(counts["children"]<usage["calls"] and all(after[k]<=usage[k] for k in usage)
            and counts["retry_after_failure"]<=counts["failed_commands"]<=counts["commands"]
            and (same or 0)<=counts["large_reads"]<=counts["commands"],"period counters")
    return dict(start=start,check=check,through=through,turn_status=option(row["turn_status"],STATUSES),
                usage=usage,after_check=after,**counts,identical_large=same,
                retries_per_100=round(100*counts["retry_after_failure"]/counts["commands"],2)
                if counts["commands"] else None)


def identical(a,b):
    return bool(a and a==b and re.fullmatch("[a-f0-9]{64}",a))


def small_pair(old,new):
    a,b=old["response"],new["response"]
    if not (a and b and identical(a["condition"],b["condition"])):
        return None
    x,y=meter(a["usage"]),meter(b["usage"])
    for item,row in ((x,old),(y,new)):
        require(item["calls"]==1 and all(item[k]<=row["after_check"][k] for k in COUNTS),"response subset")
    return dict(before=x,after=y,saved=savings(x,y))


def pack_series(row):
    if not row:
        return None
    n=number(row["packages"])
    fixed=number(row["failed_then_repacked"])
    require(0<=fixed<n<=8,"repack denominator")
    return dict(packages=n,failed_then_repacked=fixed)


def mixed_counts(row):
    result={}
    for key in ("on","off"):
        x={k:number(row[key][k]) for k in ("due","on_time","silent","undisturbed","questions","timely",
                                           "extra","restricted","withheld","pending")}
        require(0<x["due"]>=x["on_time"] and 0<x["silent"]>=x["undisturbed"]
                and x["timely"]<=x["questions"] and 0<x["restricted"]<=x["questions"]
                and x["restricted"]>=x["withheld"]+x["pending"],"receipt denominators")
        result[key]=x
    return result


def same_scenarios(a,b):
    if not (a and b and identical(a["scope"],b["scope"])):
        return None
    before,after=mixed_counts(a),mixed_counts(b)
    change={}
    for key in ("on","off"):
        x,y=before[key],after[key]
        if any(x[k]!=y[k] for k in ("due","silent","questions","restricted")):
            return None
        change[key]={k:y[k]-x[k] for k in ("on_time","undisturbed","timely","extra","withheld","pending")}
    return dict(before=before,after=after,change=change)


def quality_change(data,base,new,answer):
    a,b=base["quality"],new["quality"]
    goal=identical(base["contract"],new["contract"])
    result=dict(status="unknown",contract_verified=goal,mail=None,mixed=None,rework=None,
                unseen_score=None,agreement=None,product_token_saving=None,maintenance_cost=None,cross_model=None)
    if data["role"]!="engine":
        answer.append("评测侧只报本侧投入。工程表现见工程侧，同包一致性另核。")
        return result
    if not (a and b):
        answer.append("缺少同包实物或基准，不能判断质量和改包次数。")
        return result
    stage=data["product"]
    require(stage and b["archive"][:16]==stage["archive"] and b["version"]==stage["version"]
            and iso(b["sealed"])==stage["sealed"] and b["passed"]==stage["passed"]
            and b["attempts"]==stage["attempts"],"comparison package")
    if not identical(a["goal"],b["goal"]):
        result["status"]="goal_changed"
        answer.append("交付目标已变，优先核对原方向。")
        return result
    if not identical(a["tests"],b["tests"]):
        result["status"]="checks_changed"
        answer.append("验装条件改变，质量和改包次数暂不对比。")
        return result
    same=identical(a["archive"],b["archive"])
    wheel=identical(a["wheel"],b["wheel"])
    if not same and not iso(base["enabled"])<=stage["sealed"]<=data["as_of"]:
        result["status"]="outside_window"
        answer.append("候选不在升级后的交付窗口，未归为新成果。")
        return result
    left,right=pack_series(a["series"]),pack_series(b["series"])
    if not same and a["version"]!=b["version"] and left and right:
        count=right["failed_then_repacked"]-left["failed_then_repacked"]
        result["rework"]=dict(before=left,after=right,change=count)
        answer.append(f"各取一个发行版本，验装失败后改包 {left['failed_then_repacked']} → {right['failed_then_repacked']} 次。")
    if not same and (stage["result"]!="checks_passed" or not stage["delivered"] or stage["direct_links"]!=2):
        result["status"]="install_failed" if stage["result"]=="failed" else "delivery_pending"
        answer.append("新包验装失败，优先排查。" if stage["result"]=="failed" else "新包验装或交付证据不齐。")
        return result
    mail=transitions(a["mail"],b["mail"])
    observed=data["mail_regression"]
    if mail:
        for mode,marks in zip(("on","off"),b["mail"]["marks"]):
            require(observed and all(marks.count(k)==observed[mode][name] for k,name in
                    zip("pfru",("pass","fail","review","unverified"))),"judgment mismatch")
    mixed=same_scenarios(a["mixed"],b["mixed"])
    result.update(mail=mail,mixed=mixed)
    worse=bool(mail and any(x["lost"] or x["new_fail"] for x in mail.values()))
    better=bool(mail and any(x["fixed"] for x in mail.values()))
    if mixed:
        for x in mixed["change"].values():
            for k in ("on_time","undisturbed","timely","withheld","extra","pending"):
                gain=-x[k] if k in ("extra","pending") else x[k]
                worse|=gain<0
                # Fewer pending cases alone do not prove correct handling.
                better|=gain>0 and k!="pending"
    if mail and not (same or wheel):
        answer.append("旧题逐项核对，许可开、关分别修好 " +
                      "、".join(str(x["fixed"]) for x in mail.values())+" 项，原通过转差 "+
                      "、".join(str(x["lost"]) for x in mail.values())+" 项。")
    if worse:
        result["status"]="regression_risk"
        answer.append("有退步信号，先核对失败、漏提醒、误扰和权限。不能据用量减少认定增效。")
    elif same or wheel:
        result["status"]="same_package" if same else "same_wheel"
        answer.append("还是原包，未计入新进展。" if same else "安装件未变，改包不能证明能力提升。")
    elif not goal or not (mail and mixed):
        result["status"]="partial"
        answer.append("共同目标或同条件结果未齐，不能确认整体进步。")
    elif better:
        result["status"]="better_on_measured_cases"
        answer.append("已测旧样本有改善，未见所列指标下降。换批效果另核。")
    else:
        result["status"]="no_demonstrated_gain"
        answer.append("现有同条件样本还没有证明质量提升。")
    return result


def describe(diff):
    return f"减少 {diff:,}" if diff>0 else f"增加 {-diff:,}" if diff<0 else "持平"


def clean_pairs(row,before,after):
    if not row:
        return None
    counts={k:number(row[k]) for k in ("reads","distinct","seen_before","pairs")}
    n=counts["pairs"]
    require(iso(row["cutoff"])==before["through"] and n<=counts["seen_before"]<=counts["distinct"]
            <=counts["reads"]<=after["large_reads"],"read scope")
    if n:
        a,b=meter(row["before"]),meter(row["after"])
        require(a["calls"]==b["calls"]==n and all(b[k]<=after["after_check"][k] for k in COUNTS),"paired usage")
        counts.update(before=a,after=b,saved=savings(a,b))
    return counts


def compare_stage(data,material):
    """Only same-lane, matched observations. Rebuild the public shape from scalar allowlists."""
    base,new=material["base"],material["current"]
    ref=base["anchor"]
    require(base["role"]==ref["role"]==data["role"] and base["schema"]==1 and ref["valid"] is True
            and ref["since"]==data["from"] and ref["first"]==data["first_response"],"scope changed")
    old=period(base["period"])
    gate=iso(base["enabled"])
    require(old["through"]==iso(ref["until"])<gate,"invalid cutoff")
    reply=["升级前基准已固定，等待本版正常开工并产生新用量。"]
    out=dict(schema=1,status="waiting",before=old,after=None,last_completed=None,matched_work=None,first_check_response=None,
             quality=None,answer=reply,after_minus_before=None,since_baseline=None)
    cov=data["coverage"]
    if any(cov[k] for k in ("no_detail","missing","partial","detached","bad_usage","unparsed","counter_gaps",
                            "unconfirmed_parent","snapshot_missing","dup_usage")) or not (
            cov["with_usage"]==cov["thread_match"]==cov["indexed"]>=ref["threads"]):
        out.update(status="incomplete",answer=["本次计量覆盖不全，暂不比较。"])
        return out
    start,end=meter(ref["meter"]),meter(data["development"])
    change={k:number(end[k]-start[k]) for k in COUNTS}
    require(change["calls"] or not any(change.values()),"revised meter")
    out["since_baseline"]=meter(change) if change["calls"] else None
    tail=[]
    if new.get("completed") and data["management"].get("brief_pair"):
        last=period(new["completed"])
        last["ended"]=iso(new["completed"]["ended"])
        if (last["turn_status"]=="completed" and gate<=last["start"] and last["through"]<=last["ended"]<=data["as_of"]
                and all(last["usage"][k]<=change[k] for k in COUNTS)):
            out["last_completed"]=last
            tail.append(f"另列最近有开工和交付回执的已结束轮，共 {last['usage']['total']:,} Token，勿重复相加。")
    if new["period"] is None or not data["management"]["brief_check_at"]:
        reply.extend(tail)
        return out
    current=period(new["period"])
    if current["start"]<gate:
        out.update(status="crossed_boundary",answer=["本轮跨越升级时点，不能归为升级后样本。"])
        return out
    require(current["check"]<=data["management"]["brief_check_at"]<=current["through"]<=data["last_response"]
            and all(current["usage"][k]<=change[k] for k in COUNTS),"outside observation")
    a,b=old["usage"],current["usage"]
    diff={k:b[k]-a[k] for k in b}
    out.update(status="observed",after=current,after_minus_before=diff)
    reply[:]=[f"截至取样，阶段总量 {a['total']:,} → {b['total']:,} Token，非缓存输入 "
              f"{a['uncached']:,} → {b['uncached']:,}，输出 {a['output']:,} → {b['output']:,}。"]
    if current["turn_status"]!="completed":
        reply.append("本轮尚未见结束回执，尾段用量待补。")
    if identical(base["ticket"],new["ticket"]) and identical(base["contract"],new["contract"]):
        delta=out["matched_work"]=savings(a,b)
        reply.append(f"同条件已交付工作各一项，总量{describe(delta['total'])}，变化幅度 {abs(delta['percent'])}%。")
    else:
        reply.append("缺少可完整配对的同任务交付，整项节省未知。")
    pair=out["first_check_response"]=small_pair(base["period"],new["period"])
    if pair:
        d=pair["saved"]
        reply.append(f"开工核对后首个响应各一次，总量{describe(d['total'])}，非缓存输入"
                     f"{describe(d['uncached'])}，输出{describe(d['output'])}。只代表这一步。")
    else:
        observations={}
        for side,row in (("before",base["period"]),("after",new["period"])):
            item=row["response"]
            value=meter(item["usage"]) if item else None
            if value:
                require(value["calls"]==1 and all(value[k]<=row["after_check"][k] for k in COUNTS),"unpaired usage")
            observations[side]=value
        out["unpaired_check_responses"]=observations
        reply.append("开工响应不独立或偏好版本、模型、推理档位未对齐，保留已知用量，不计算这一步的节省。")
    if data["role"]=="engine":
        reads=out["paired_reads"]=clean_pairs(new["period"].get("paired_reads"),old,current)
        if reads and reads["pairs"]:
            reply.append(f"同命令且同大段结果配成 {reads['pairs']} 对，紧邻响应的总量"
                         f"{describe(reads['saved']['total'])}，不能单独归因于读取。")
    reply.append(f"失败后重试从 {old['retry_after_failure']}/{old['commands']} 到 "
                 f"{current['retry_after_failure']}/{current['commands']}，分母为命令数，只作返工线索。")
    try:
        notes=[]
        result=quality_change(data,base,new,notes)
        result["direction"]="unverified"
        if data["role"]=="engine":
            linked=option(new.get("linked"),(None,"submitted","claimed","replied","revision"))
            # Only a matched public receipt count. Do not forward either side's exchange state or verdict.
            result["same_package_receipts"]=1 if linked in ("revision","replied") else None
            if result["status"] in ("regression_risk","install_failed","goal_changed") or linked=="revision":
                result["direction"]="investigate"
                notes.append("先复核同包交付和原目标下的退步风险。")
            elif result["contract_verified"]:
                if result["status"]=="better_on_measured_cases":
                    result["direction"]="progress_on_old_inputs"
                elif result["status"] in ("same_package","same_wheel","no_demonstrated_gain"):
                    result["direction"]="no_new_gain_demonstrated"
            if result["rework"] is None:
                notes.append("未取得两批可比的改包记录。")
            if result["mixed"]:
                for mode,label in (("on","开"),("off","关")):
                    r=result["mixed"]["after"][mode]
                    notes.append(f"许可{label}，按时提醒 {r['on_time']}/{r['due']}，静默 {r['undisturbed']}/{r['silent']}，"
                                 f"额外提醒 {r['extra']}，明确拒绝 {r['withheld']}/{r['restricted']}，待核 {r['pending']}。")
            notes.append("换用户、来源及模型的效果、接入维护成本和产品运行节省仍须另核。")
        if not result["contract_verified"]:
            notes.append("共同目标绑定待核，暂不能判断方向。")
        out["quality"]=result
        reply.extend(notes)
    except (ValueError,KeyError,IndexError,TypeError,AttributeError,OverflowError,OSError):
        reply.append("质量证据未能对齐，暂不作比较。")
    reply.extend(tail)
    return out


def safe_comparison(data,material):
    try:
        return compare_stage(data,material)
    except (ValueError,KeyError,IndexError,TypeError,AttributeError,OverflowError,OSError):
        return dict(schema=1,status="invalid_reference",answer=["基准、时间或用量校验未通过，暂不比较。"])


RESULT_KINDS=("dataset","evaluation","replay","integration","regression","scorer")
ORIGINS=("public_events","public_mail","public_other","controlled_variant","synthetic","mixed","unknown")
TOPICS=("timing","duplicate","permission","preference","recipient","delivery","interruption","integration","mixed","unknown")
TOTALS=("cases","unique","valid","valid_added","labeled","held_out","passed","failed","pending",
        "missed","extra","late","wrong_recipient","unauthorized","regressed","repaired")
INTERVAL=("covered_from","covered_to","open_at_start","arrivals")
RESULT_FIELDS=("role","at","started","source","topic",*TOTALS,*INTERVAL)


def output_summary(row,role):
    """A mapped, shareable result only. Never promote a file edit or a count difference to a result."""
    require(type(row) is dict and row["role"]==role and set(row)<=set(RESULT_FIELDS)|{"kind"},"result scope")
    kind=option(row["kind"],RESULT_KINDS)
    at=iso(row["at"])
    start=iso(row.get("started"))
    require(at and (start is None or start<at),"result time")
    out=dict(kind=kind,at=at,source=option(row.get("source","unknown"),ORIGINS),
             topic=option(row.get("topic","unknown"),TOPICS))
    if start:
        out["started"]=start
    counts={k:number(row[k]) for k in TOTALS if k in row}
    cases=counts["cases"]
    require(all(n<=cases for n in counts.values()),"case counts")
    require(counts.get("valid",0)<=counts.get("unique",cases),"unique cases")
    require(sum(counts.get(k,0) for k in ("passed","failed","pending"))<=cases,"disjoint results")
    if "valid_added" in counts:
        require(kind=="dataset" and start and counts["valid_added"]<=counts["valid"],"new cases")
    out.update(counts)
    if any(k in row for k in INTERVAL):
        # Require complete intake coverage of exactly this work interval, never a queue snapshot.
        require(role=="review" and start and iso(row["covered_from"])==start and iso(row["covered_to"])==at,
                "intake coverage")
        out["open_at_start"]=number(row["open_at_start"])
        out["arrivals"]=number(row["arrivals"])
    return out


ACTIVITY_KEYS=("calls","fresh","output","commands","nonzero","exit_unknown","edits","incomplete",
               "spawned","followup","child_completed","child_failed")
COMMAND_KEYS=tuple("cmd_"+name for name in native.OPERATIONS)


def activity_timeline(cells):
    """Copy only approved counters. Missing old command tags are distinct from unrecognized invocations."""
    keys=ACTIVITY_KEYS+COMMAND_KEYS+("cmd_unmarked",)
    totals={actor:dict.fromkeys(keys,0) for actor in ("lead","children")}
    slots={}
    for ts,actor,source in cells:
        actor=option(actor,("lead","children"))
        require(0<number(ts)<253402300799000 and ts%600000==0,"activity time")
        amounts={k:number(source.get(k,0)) for k in ACTIVITY_KEYS+COMMAND_KEYS}
        amounts["cmd_unmarked"]=number(amounts["commands"]-sum(amounts[k] for k in COMMAND_KEYS))
        require(amounts["nonzero"]+amounts["exit_unknown"]<=amounts["commands"],"command counts")
        row=slots.setdefault(ts,dict(start=native.stamp(ts)))
        require(actor not in row,"duplicate activity cell")
        row[actor]={k:v for k,v in amounts.items() if v}
        for k,v in amounts.items():
            totals[actor][k]=number(totals[actor][k]+v)
    recent=[slots[t] for t in sorted(slots)[-12:]]
    return dict(minutes=10,active_windows=len(slots),totals=totals,recent=recent)


# Explicit project-owner summaries only. Never mine report text, model traces or task names.
# Codes describe evidence, never constrain research or authorize a task.
ISSUES = "integration attention context timing cost interruption preference permission reliability quality evaluation adoption other".split()
ROUTES = ("raw_facts adapter_rules fixed_rules per_event simple_batch dedup incremental shared_state queue "
          "priority preempt model_only small_model large_model hybrid retrieve confirm recheck local_only "
          "direct baseline existing_framework user_trial replay installed_entry cross_source cross_model "
          "context_window preference_learning retrieval_cache policy_rules semantic_filter late_binding "
          "outcome_check reply_check control other").split()
REASONS = ("answer_given transferable stale_state ambiguous missed extra wrong_user unsafe slow costly "
           "incomplete biased simpler reuse noise context_missing overfit quality_loss no_gain "
           "lower_cost faster fewer_interruptions fewer_misses closer_to_use untested unknown other").split()
PROBES = "new_source new_model new_user new_wording actual_delivery changed_state revoke overload lower_cost control real_use none unknown other".split()
STEPS = "compare try adopt change stop recheck".split()
ALTERNATIVES = "testing deferred rejected replaced undecided".split()
SITUATIONS = ("new_source changed_recipient ambiguous_request pause resume correction withdrawal "
              "urgent_arrival duplicate_event stale_context burst foreground interruption "
              "install integration baseline scoring replay cost other").split()
INTEGRATION = "considering integrated reproduced deferred rejected reverted unknown".split()
MEASURES = "missed extra late wrong_user unauthorized completed correct passed changed_core tokens elapsed_ms".split()
SAMPLES = "synthetic replay self_use user_trial public_input controlled".split()


# One pair from the same conditions. Counts are per target or per event as named.
PAIR_COUNTS = ("due","critical_due","critical_correct_on_time","critical_missed","chat_due",
               "chat_correct_on_time","missed","late","incorrect","extra","received","correct_on_time")
PAIR_METRICS = PAIR_COUNTS+("tokens","failed_calls","critical_p95_ms","chat_p95_ms")


def paired_effect(item):
    require(type(item) is dict and set(item)=={"source","baseline","model","concurrency","cases","metrics","metered"},
            "pair fields")
    n = number(item["cases"])
    out = dict(source=option(item["source"],SAMPLES), baseline=option(item["baseline"],("per_event","simple_batch","prior")),
               model=option(item["model"],("a","b","other","none")), concurrency=number(item["concurrency"]),
               cases=n, metered=item["metered"])
    rows=item["metrics"]
    require(0<n<=10**9 and out["concurrency"] in (1,2) and type(out["metered"]) is bool
            and type(rows) is list and 0<len(rows)<=len(PAIR_METRICS),"pair scope")
    values={}
    for row in rows:
        require(type(row) is list and len(row)==3 and row[0] in PAIR_METRICS and row[0] not in values,"pair metric")
        values[row[0]]=[number(v) for v in row[1:]]
    require(set(PAIR_COUNTS)<=values.keys() and ("tokens" in values)==item["metered"],"pair coverage")
    for i in range(2):
        v={key:pair[i] for key,pair in values.items()}
        require(v["missed"]<=v["due"] and v["received"]==v["due"]-v["missed"]+v["extra"]
                and v["critical_missed"]<=min(v["critical_due"],v["missed"])
                and v["critical_correct_on_time"]+v["critical_missed"]<=v["critical_due"]<=v["due"]
                and v["critical_due"]-v["critical_missed"]<=v["due"]-v["missed"]
                and v["critical_due"]-v["critical_correct_on_time"]-v["critical_missed"]
                    <=v["due"]-v["missed"]-v["correct_on_time"]
                and ("critical_p95_ms" not in v or v["critical_due"]>v["critical_missed"])
                and v["chat_correct_on_time"]<=v["chat_due"]<=v["due"]
                and v["chat_due"]-v["chat_correct_on_time"]<=v["due"]-v["correct_on_time"]
                and ("chat_p95_ms" not in v or (v["chat_due"]>0 and v["due"]>v["missed"]))
                and max(v["critical_correct_on_time"],v["chat_correct_on_time"])<=v["correct_on_time"]
                and v["correct_on_time"]+max(v["incorrect"],v["late"])<=v["due"]-v["missed"]
                <=v["correct_on_time"]+v["incorrect"]+v["late"],"inconsistent pair")
    for key in ("due","critical_due","chat_due"):
        require(values[key][0]==values[key][1],"changed population")
    out["metrics"]=[[k,*values[k]] for k in PAIR_METRICS if k in values]
    return out


def decisions(rows, role, *, skipped=None):
    """Bounded, typed facts. Invalid optional rows do not block an existing delivery."""
    if role not in native.LANES or type(rows) is not list or len(rows)>32:
        return []
    unique_rows={}
    for row in rows:
        try:
            require(type(row) is dict and set(row)<={"at","issue","step","pick","why","vs","probe","measure","archive","prior","effect","situation","integration"},"keys")
            at=native.ms(row["at"])
            require(0<at<=int(datetime.datetime.now(datetime.timezone.utc).timestamp()*1000),"timestamp")
            out={"at":native.stamp(at)}
            for k,codes in (("issue",ISSUES),("step",STEPS),("pick",ROUTES),("why",REASONS),("probe",PROBES)):
                require(row[k] in codes,"label")
                out[k]=row[k]
            for k,codes in (("situation",SITUATIONS),("integration",INTEGRATION)):
                if k in row:
                    out[k]=option(row[k],codes)
            vs=row.get("vs",[])
            require(type(vs) is list and len(vs)<=4,"options")
            seen={row["pick"]}
            out["vs"]=[]
            for item in vs:
                require(type(item) is list and len(item)==3,"option")
                route,status,why=item
                require(route in ROUTES and route not in seen and status in ALTERNATIVES and why in REASONS,"option fields")
                seen.add(route)
                out["vs"].append([route,status,why])
            if "prior" in row:
                prior=native.ms(row["prior"])
                require(0<prior<at,"previous decision")
                out["prior"]=native.stamp(prior)
            if "archive" in row:
                require(re.fullmatch(r"[0-9a-f]{64}",row["archive"]),"package")
                out["archive"]=row["archive"]
            if "effect" in row:
                require("archive" in out and out["archive"]!="0"*64, "unbound pair")
                out["effect"]=paired_effect(row["effect"])
            if "measure" in row:
                m=row["measure"]
                require(type(m) is list and len(m)==4,"observation")
                source,metric,n,total=m
                require(source in SAMPLES and metric in MEASURES and type(n) is int and type(total) is int
                        and 0<=n<=10**12 and 0<total<=10**9,"observation fields")
                require(metric in ("tokens","elapsed_ms") or n<=total,"denominator")
                out["measure"]=[source,metric,n,total]
            unique_rows[audit.fingerprint(out)]=out
        except (ValueError,TypeError,KeyError,AttributeError,OSError,OverflowError):
            if skipped is not None:
                skipped.append(True)
    return sorted(unique_rows.values(),key=lambda x:(x["at"],audit.fingerprint(x)))


def failure_summary(local, notes):
    """Join only on the complete local receipt AND evidence. No temporal attribution."""
    linked={}
    invalid=False
    for item in notes:
        try:
            require(type(item) is dict and set(item)=={"receipt","evidence","diagnosis"},"note fields")
            key=(item["receipt"],item["evidence"])
            require(all(re.fullmatch("[a-f0-9]{64}",v) for v in key),"reference")
            note=audit.diagnosis(item["diagnosis"])
            if key in linked and linked[key]!=note:
                invalid=True
                linked[key]=None
            else:
                linked[key]=note
        except (ValueError,TypeError,KeyError):
            invalid=True
    recent=[]
    for slot,r in local:
        key=(audit.fingerprint(r),r["evidence"])
        prior=r.get("same_prior")
        row=dict(slot=number(slot),purpose=option(r["ticket"]["purpose"],PURPOSES),
                 same_prior=number(prior) if prior is not None else None,
                 report=r.get("report_digest") is not None,cause="unknown",origin="none")
        old=linked.pop(key,False)
        current=None
        if "diagnosis" in r:
            try:
                current=audit.diagnosis(r["diagnosis"])
            except ValueError:
                invalid=True
        if old is None or (old and current and old!=current):
            row["origin"]="conflict"
            invalid=True
        elif current or old:
            row.update(current or old,origin="receipt" if current else "linked_summary")
        recent.append(row)
    # Keep linked findings even if another failure occurred before this stage.
    ranked=sorted(recent,key=lambda row:(row["origin"]!="none",row["slot"]))
    keep={r["slot"]:r for r in recent[-2:]+ranked[-4:]}
    return [keep[k] for k in sorted(keep)],bool(invalid or linked or len(keep)<len(recent))


def work_record(a,role,ledger,receipt,summaries,choices=None):
    allowed=("submitted",) if role=="engine" else ("picked_up","returned")
    record=dict(schema=1,handoff=option(receipt,(*allowed,None)),activity={},outcomes=None,results=None)
    if (type(choices) is dict and choices.get("role")==role and choices.get("origin") in ("summary","receipt")
            and type(choices.get("rows")) is list and len(choices["rows"])<=32):
        # Never silently turn a broken source into a claim of zero decisions.
        notes=decisions(choices["rows"],role)
        if notes or not choices["rows"]:
            record["decisions"]=dict(origin=choices["origin"],available=len(notes),recent=notes[-8:])
            if choices.get("partial") is True:
                record["decisions"]["partial"]=True
    if a.get("activity_cells"):
        record["timeline"]=activity_timeline(a["activity_cells"])
    for actor in ("lead","children"):
        group=a.get("edits",{}).get(actor)
        if group is None:
            continue
        hints={}
        for name,row in group["hints"].items():
            counts={k:number(row[k]) for k in native.EDIT_OPS if k in row}
            hints[option(name,native.EDIT_GROUPS)]=dict(last=native.stamp(number(row["last"])),**counts)
        record["activity"][actor]=dict(incomplete=number(group["incomplete"]),
                                       unclassified=number(group["unclassified"]),hints=hints)
    if ledger is not None and "outcomes" in ledger:
        totals={option(k,PURPOSES):{option(s,OUTCOMES):number(n) for s,n in v.items()}
                for k,v in ledger["outcomes"].items()}
        if sum(sum(row.values()) for row in totals.values())==ledger["closed"]:
            record["outcomes"]=totals
    if summaries is not None:
        require(type(summaries) is list and len(summaries)<=3,"summary limit")
        record["results"]=[output_summary(row,role) for row in summaries]
    return record


def wait_note(row):
    """An optional, already shareable declaration. Never infer a motive from elapsed time."""
    try:
        require(type(row) is dict and set(row)=={"at","reason","resume"},"wait fields")
        at=iso(row["at"])
        require(at,"wait time")
        return dict(at=at,
                    reason=option(row["reason"],("blocked","no_gain","paused","permission","budget",
                                                 "capacity","no_package","work_ready")),
                    resume=option(row["resume"],("input","new_evidence","authorized","budget","capacity","now")))
    except (ValueError,TypeError,AttributeError,OverflowError,OSError):
        return None


def waiting(lane,choices,since,until):
    """An observed tool call and a stated reason are deliberately separate evidence."""
    raw=lane.get("lead_sleep")
    out={}
    if raw and since<=iso(raw["at"])<=until:
        at,done=iso(raw["at"]),iso(raw["returned"])
        out["call"]=dict(at=at,returned=done if done and at<=done<=until else None)
    if (type(choices) is dict and choices.get("role")=="review"
            and choices.get("origin") in ("summary","receipt")):
        note=wait_note(choices.get("wait"))
        if note and since<=note["at"]<=until:
            out["declared"]=note
    return out


def rollout(data,role,target,*,ready=None,since=None):
    """Check one trusted aggregate without its derived fields. Never a ticket or an authorization."""
    require(role in native.LANES and data["role"]==role and data["schema"]==1,"scope")
    require(version(target) and version(data["collector"]),"release")
    m=data["management"]
    prefs=m.get("coordination_review") or {}
    pin=version(ready) or version(prefs.get("ready"))
    end=iso(data["as_of"])
    start=max(iso(data["from"]),iso(since) or iso(data["from"]))
    out=dict(program="different",cycle="unknown",brief="unknown",preference="unknown",
             results="unknown",decision="unknown",restore="unknown")
    if role=="review":
        out.update(wait="unknown",independent="unknown")
    else:
        out["install"]="unknown"
    if data["collector"]!=target or end<start:
        if end<start:
            out["program"]="older_sample"
        return out
    out["program"]="matched"
    if pin and prefs.get("read")=="validated" and prefs.get("ready")==pin:
        out["preference"]="prepared"
    checked=iso(m.get("role_check_at"))
    if not checked or not start<=checked<=end:
        return out
    out["cycle"]="check_only"
    if iso(m.get("brief_check_at"))==checked:
        out["brief"]="check_only"
    pair=m.get("role_use_pair") or {}
    stage=iso(pair.get("stage"))
    if (m.get("role_adopted_collector")==target and iso(pair.get("check"))==checked
            and stage and checked<stage<=end and audit.version(pair.get("ready"))):
        out["cycle"]="paired"
        brief=m.get("brief_pair") or {}
        if (out["brief"]=="check_only" and iso(brief.get("check"))==checked
                and iso(brief.get("stage"))==stage):
            out["brief"]="paired"
        if out["preference"]=="prepared" and pair["ready"]==pin:
            out["preference"]="paired"
    record=data.get("work_record") or {}
    def current(row):
        return checked<=iso(row["at"])<=end
    rows=[r for r in record.get("results") or [] if current(r)]
    if rows:
        out["results"]="reported"
    if any(current(r) for r in (record.get("decisions") or {}).get("recent",[])):
        out["decision"]="reported"
    if role=="engine":
        package=data.get("product") or {}
        delivered=iso(package.get("delivered"))
        if (m.get("preflight")=="passed" and m.get("preflight_before_install") is True
                and package.get("result")=="checks_passed" and package.get("direct_links")==2
                and delivered and checked<=delivered<=end and checked<=(iso(package.get("sealed")) or "")<=delivered):
            out["install"]="delivered"
    else:
        if any(r.get("open_at_start")==r.get("arrivals")==0 and r.get("cases",0)>0
               and (r.get("kind") in ("replay","scorer","evaluation") or
                    (r.get("kind")=="dataset" and 0<r.get("valid_added",0)<=r.get("valid",0)<=r["cases"]))
               and r.get("started") and checked<=iso(r["started"])<iso(r["at"]) for r in rows):
            out["independent"]="covered_output"
        obs=m.get("review_wait") or {}
        call=obs.get("call")
        note=wait_note(obs.get("declared"))
        if call and current(call):
            out["wait"]="reason_missing"
            if note and note["at"]==iso(call["at"]):
                out["wait"]=("review_needed" if note["reason"] in ("work_ready","no_package")
                             or note["resume"]=="now" else "reason_reported")
        elif note and current(note):
            out["wait"]="declaration_only"
    return out


def source_receipt(record):
    """Only fixed codes, counts and content/commit identities may enter the private summary."""
    out=dict(private=option(record["private"],("held","verified")),
             public=option(record["public"],("off","held","verified")))
    if "content" in record:
        require(re.fullmatch(r"[0-9a-f]{64}",record["content"]) and 0<number(record["files"])<=2000,"manifest")
        out.update(content=record["content"],files=record["files"])
    if out["private"]=="verified":
        require("content" in out and version(record["commit"]),"private receipt")
        out["commit"]=record["commit"]
    if out["public"]=="verified":
        require("commit" in out and version(record["published"]),"public receipt")
        out["published"]=record["published"]
    return out


def restore_output(row,role):
    require(set(row)=={"role","core","at"} and row["role"]==role and
            re.fullmatch("[a-f0-9]{64}",row["core"]) and 0<number(row["at"])<253402300800,"restore receipt")
    return dict(row)


def validated_maintenance(row,release):
    require(type(row) is dict and set(row)=={"bootstrap","manifest","selected","state","candidate","archive","full"}
            and version(row["selected"])==release and version(release)
            and all(type(row[k]) is bool for k in ("archive","full"))
            and all(re.fullmatch("[a-f0-9]{64}",row[k]) for k in ("bootstrap","manifest")),"maintenance")
    version(row["candidate"])
    option(row["state"],("current","review_required","invalid","incompatible","unavailable"))
    return dict(row)


def observed_work(a,checked):
    w=a.get("behavior")
    if not checked or not w or iso(w["start"])!=checked or iso(w["through"])<=checked:
        return None
    out={k:number(w[k]) for k in ("commands","spawned","continued","returns","three_errors","large_repeats")}
    if w.get("identical_after_first") is not None:
        out["identical_after_first"]=number(w["identical_after_first"])
    return dict(out,start=checked,through=iso(w["through"]))


def wire(doc):
    # Preserve the readable form when it fits. Whitespace never outranks evidence.
    raw=(json.dumps(doc,indent=2,sort_keys=True,ensure_ascii=False,allow_nan=False)+"\n").encode()
    if len(raw)>MAX_BYTES and "evidence_links" in doc["data"]["management"]:
        raw=(audit.canonical(doc)+"\n").encode()
    return raw


def last_cycle(row):
    """Only the preceding version probe. Never forward display data or local filenames."""
    require(row["role"]=="engine" and re.fullmatch("[a-f0-9]{64}",row["archive"])
            and re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}\.dev\d{1,5}",row["version"]),"version probe")
    out=dict(archive=row["archive"][:16],version=row["version"])
    for k in ("rules","observer","private"):
        out[k]=version(row[k])
    out["documents"]=option(row["documents"],("checked","failed"))
    out["ideas"]=option(row["ideas"],("checked","failed","off"))
    if out["ideas"]=="checked":
        require(number(row["high"])<=999999999,"reference sequence")
        out["high"]=row["high"]
    require(out["private"] or (out["documents"]=="failed" and out["ideas"]!="checked"),"unpinned")
    return out


def compact(view, role, release, *, product=None, ledger=None, program="unknown", preference=None, sources=None, maintenance=None, restored=None, version_sync=None,
            capture=None, regression=None, benefit=None, receipt=None, summaries=None, choices=None, preflight=None, references=None, reference_sync=None, before_install=None, research=None):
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
    outputs_by_id={}
    routines={}
    for event in a.get("observed_boundaries",[]):
        if event["kind"]=="routine_check":
            if event["collector"]==release and version(event["revision"]) and event["mode"] in policy.FOCUS:
                routines[iso(event["at"])]=dict(revision=event["revision"],mode=event["mode"])
            continue
        if event["kind"]=="idea_stage":
            # Evidence of a root command's output, not a read or a decision.
            ids=event.get("ids")
            if (audit.version(event.get("collector")) and type(ids) is list and 0<len(ids)<=4
                    and all(type(n) is int and 0<n<=999999999 for n in ids)):
                for n in ids:
                    outputs_by_id[n]=dict(n=n,at=iso(event["at"]),collector=event["collector"])
            continue
        if event["collector"]!=release:
            # A later switch or rollback cannot complete a previous check on this pin.
            if event["kind"]=="observer_check":
                seen_check=shown=pin_at_check=None
                adoption=shown_pair=at_stage=None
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
    observed=observed_work(a,seen_check)
    when = max(filter(None,[iso(a["last"]),observed and observed["through"],end,iso(last["at"]) if last else None,seen_check,at_stage,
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
        "work_record":work_record(a,role,ledger,receipt,summaries,choices),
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
    if references is not None:
        payload["management"]["references"]=option(references,("off","stage","check_stage"))
    if preflight is not None:
        require(stage and role=="engine", "engineering only")
        payload["management"]["preflight"]=option(preflight,GATES)
        if before_install is True:
            require(preflight=="passed" and stage["direct_links"]==2,"missing installation evidence")
            payload["management"]["preflight_before_install"]=True
    if references in ("stage","check_stage") and reference_sync is not None:
        state=option(reference_sync["state"],("absent","invalid","legacy","pending","current","timeout","failed"))
        seen,loaded,ids=(reference_sync[k] for k in ("seen","loaded","flushed"))
        require(type(seen) is int and type(loaded) is int and 0<=seen<=loaded<=999999999
                and type(ids) is list and len(ids)<=4 and all(type(n) is int and 0<n<=seen for n in ids)
                and ids==sorted(set(ids)),"invalid reference sync")
        payload["management"]["reference_sync"]=dict(state=state,seen=seen,loaded=loaded,flushed=ids)
    if outputs_by_id:
        payload["management"]["reference_output"]=[outputs_by_id[n] for n in sorted(outputs_by_id)[-4:]]
    if benefit is not None:
        payload["comparison"]=safe_comparison(payload,benefit)
    # The optional record must never push an otherwise deliverable stage over the old limit.
    def fits():
        sample=dict(data=payload,sent_at="2000-01-01T00:00:00+00:00")
        return len(wire(sample))<=MAX_BYTES
    # Reserve space ahead of optional timelines.
    additions={}
    if restored and native.ms(payload["from"])<=restored["at"]*1000<=native.ms(when):
        additions["restore_output"]=restore_output(restored,role)
    if maintenance:
        additions["maintenance"]=validated_maintenance(maintenance,release)
    if seen_check in routines and coordinator and coordinator["read"]=="validated":
        current=routines[seen_check]
        if current["revision"]==coordinator["observed"] and current["mode"]==preference.get("routine"):
            additions["routine"]=dict(current,shown=seen_check)
    if observed:
        additions["behavior"]=observed
    payload["management"].update(additions)
    if sources is not None:
        additions["sources"]=source_receipt(sources)
        require(role=="engine" or additions["sources"]["public"]!="verified","role isolation")
        payload["management"]["sources"]=additions["sources"]
    record=payload["work_record"]
    links=None
    if research and research["role"]==role:
        source=choices if choices and choices["role"]==role else {}
        finding=record.get("decisions")
        state=("unmatched" if research["unbound"] else
               "partial" if source.get("partial") else
               "available" if finding and finding["available"] else "empty" if finding else
               "unavailable" if research["configured"] else "not_configured")
        try:
            failures,partial=failure_summary(research["failures"],source.get("failures",[]))
        except (TypeError,ValueError,KeyError,RecursionError,OverflowError):
            failures,partial=[],True
        if failures:
            record["failures"]=failures
        links=dict(decisions=state,results="partial" if research["missing"] else
                   "available" if summaries else "empty" if summaries==[] else
                   "unmatched" if research["bundled"] and research["unbound"] else
                   "unavailable" if research["bundled"] and research["configured"] else "not_configured",
                   failures="no_ledger" if ledger is None else "partial" if partial or source.get("failures_invalid")
                   else "unknown_cause" if any(r["cause"]=="unknown" for r in failures)
                   else "available" if failures else "none", bundled=research["bundled"])
        additions["evidence_links"]=links
        payload["management"]["evidence_links"]=links
    # Prefer dated findings and primary receipts over the oldest activity windows.
    # Evict optional entries before the original envelope, retaining the newest
    # comparison whenever possible. Never remove parts of one paired observation.
    timeline=record.get("timeline")
    if research and timeline:
        while timeline["recent"] and not fits():
            timeline["recent"].pop(0)
    notes=payload["work_record"].get("decisions")
    if notes is not None:
        while len(notes["recent"])>1 and not fits():
            notes["recent"].pop(0)
            if links:
                links["decisions"]="partial"
        if research and not fits() and timeline:
            payload["work_record"].pop("timeline",None)
        if not fits():
            del payload["work_record"]["decisions"]
            if links:
                links["decisions"]="trimmed"
    if not fits() and record.get("failures"):
        while record["failures"] and not fits():
            record["failures"].pop(0)
            if links:
                links["failures"]="trimmed"
        if not record["failures"]:
            del record["failures"]
    # Earlier callers without the new research profile retain their previous size policy.
    timeline=payload["work_record"].get("timeline")
    if timeline:
        while timeline["recent"] and not fits():
            timeline["recent"].pop(0)
        if not fits():
            del payload["work_record"]["timeline"]
    if not fits():
        payload["work_record"]["activity"]=None
        if not fits():
            del payload["work_record"]
    if "work_record" not in payload and links:
        payload["management"].pop("evidence_links",None)
        additions.pop("evidence_links",None)
    if not fits():
        for key in reversed(additions):
            del payload["management"][key]
            if fits():
                break
    # Use only retained evidence and spare bytes. No new poll, upload or history eviction.
    management=payload["management"]
    if role=="review":
        observed=waiting(a,choices,payload["from"],when)
        if observed:
            management["review_wait"]=observed
            if not fits():
                del management["review_wait"]
    if seen_check:
        management["rollout"]=rollout(payload,role,release)
        if not fits():
            del management["rollout"]
    if role=="engine" and version_sync is not None:
        last=last_cycle(version_sync)
        if references=="off":
            last.pop("high",None)
            last["ideas"]="off"
        management["last_version_sync"]=last
        if not fits():
            del management["last_version_sync"]
    return payload


class Client:
    """Fixed endpoint. gh owns authentication. No auth output or arbitrary upload API."""
    def __init__(self, target):
        require(set(target)=={"name","id"} and re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_-]+",target["name"])
                and re.fullmatch("[0-9]+",target["id"]), "trusted local repository identity required")
        self.repo, self.identifier = target["name"], target["id"]
        self.prefix = "repos/" + self.repo
        self.reads = self.writes = 0

    def call(self, path, body=None, *, timeout=12):
        cmd = ["gh","api","--hostname","github.com",path]
        if body is not None:
            self.writes += 1
            cmd += ["--method","PUT","--input","-"]
        else:
            self.reads += 1
        proc = subprocess.run(cmd,input=audit.canonical(body).encode() if body else b"",
                capture_output=True,timeout=timeout,env=dict(os.environ,GH_PROMPT_DISABLED="1",GH_NO_UPDATE_NOTIFIER="1"))
        if proc.returncode and body is None and b"(HTTP 404)" in proc.stderr:
            return None
        require(proc.returncode==0 and len(proc.stdout)<500000,"remote conflict or unavailable")
        return audit.decode(proc.stdout)

    def private(self, *, brief=False):
        d = self.call(self.prefix,timeout=2) if brief else self.call(self.prefix)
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

    def ideas(self, role, commit):
        """One GET pinned to a confirmed private commit."""
        require(role in native.LANES and audit.version(commit),"unverified reference source")
        path="management/ideas/"+role+".json"
        entry=self.call(self.prefix+"/contents/"+path+"?ref="+commit,timeout=2)
        require(entry and entry.get("type")=="file" and entry.get("encoding")=="base64"
                and entry.get("path")==path and not entry.get("target") and not entry.get("submodule_git_url")
                and type(entry.get("size")) is int and 0<entry["size"]<=20*1024,"invalid reference source")
        raw=base64.b64decode("".join(entry["content"].split()),validate=True)
        require(len(raw)==entry["size"],"incomplete reference")
        return audit.decode(raw)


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
    # Unicode is limited to locally generated fixed sentences with validated numeric arguments.
    check=dict(data)
    if "comparison" in check:
        check["comparison"]=dict(check["comparison"],answer=[])
    require(json.dumps(check,ensure_ascii=False,allow_nan=False).isascii(),"unapproved text")
    raw=wire(doc)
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


# Trusted local products only. A static precheck never executes the product, extracts
# a member, opens paths from a manifest, changes a ticket, or certifies behavior.
GATES=("passed","hold_binding","hold_archive","hold_wheel","hold_python","hold_links","hold_changed")


def syntax(raw):
    import warnings
    require(len(raw)<=4*1024*1024, "source limit")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore",SyntaxWarning)
        compile(raw,"<source>","exec",dont_inherit=True)


def members(raw, budget):
    import io
    import zipfile
    result={}
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        seen=set()
        require(0<len(z.infolist())<=4096,"member count")
        for item in z.infolist():
            name=item.filename.removesuffix("/")
            require(name==item.orig_filename.removesuffix("/") and "\\" not in name and ":" not in name
                    and all(p not in ("",".","..") and p.rstrip(" .")==p for p in name.split("/"))
                    and name.casefold() not in seen and (item.external_attr>>16)&0o170000 in (0,0o100000,0o040000)
                    and not item.flag_bits&1,"member name")
            seen.add(name.casefold())
            if item.is_dir():
                continue
            budget[0]-=item.file_size
            require(budget[0]>=0 and item.file_size<=64*1024*1024,"size")
            result[name]=z.read(item)
    return result


def wheel_check(files, ver):
    import csv
    import io
    from email.parser import BytesParser
    meta,=[n for n in files if n.endswith(".dist-info/METADATA")]
    require(BytesParser().parsebytes(files[meta],headersonly=True).get_all("Version")==[ver],"version")
    record=meta.removesuffix("METADATA")+"RECORD"
    seen=set()
    for name,digest,size in csv.reader(io.StringIO(files[record].decode("utf-8"))):
        require(name not in seen and name in files,"record")
        seen.add(name)
        if name==record:
            require(not digest and not size,"self")
        else:
            token=base64.urlsafe_b64encode(hashlib.sha256(files[name]).digest()).decode().rstrip("=")
            require(digest=="sha256="+token and size==str(len(files[name])),"member digest")
    require(seen==set(files) and any(n.endswith(".py") for n in seen),"incomplete wheel")


def linked_files(parts, links):
    # Map only independently reviewed local relationships. Prefix wheel members with "wheel:".
    require(type(links) is list and 0<len(links)<=64,"no approved mapping")
    for link in links:
        require(type(link) is dict and set(link)=={"document","keys","target"}
                and type(link["keys"]) is list and 1<=len(link["keys"])<=8,"mapping")
        raw=parts[link["document"]]
        require(len(raw)<=1024*1024,"document")
        value=audit.decode(raw)
        for k in link["keys"]:
            require((type(value) is dict and type(k) is str) or
                    (type(value) is list and type(k) is int and k>=0),"key")
            value=value[k]
        require(value==hashlib.sha256(parts[link["target"]]).hexdigest(),"stale example")


def inspect_package(identity,ver,links,cache=None):
    """The CLI always reads the exact bytes. Only repeated observations may reuse a local pass."""
    if type(links) is not list or not 0<len(links)<=64:
        return "hold_links"
    reason="hold_binding"
    try:
        candidate=identity["candidate"]
        binding=identity["binding"]
        require(candidate.resolve(strict=True)==candidate and candidate.is_file()
                and binding.resolve(strict=True)==binding and binding.is_file()
                and binding.stat().st_size<=65536 and re.fullmatch(r"\d+\.\d+\.\d+\.dev\d+",ver),"inputs")
        def snapshot():
            st=candidate.stat()
            require(0<st.st_size<=128*1024*1024,"archive size")
            return [st.st_size,st.st_mtime_ns,st.st_ctime_ns,st.st_ino]
        stamp=snapshot()
        raw=binding.read_bytes()
        pin=audit.decode(raw)
        require(pin["archive"]==identity["archive"] and pin["rules"]["role"]=="engine"
                and re.fullmatch("[0-9a-f]{64}",pin["wheel"]),"binding")
        key=audit.fingerprint([1,sys.version,ver,stamp,pin["archive"],pin["wheel"],links])
        if cache and cache.is_file() and not cache.is_symlink() and cache.stat().st_size<=1024:
            try:
                old=audit.decode(cache.read_bytes())
                if old==dict(key=key,status="passed"):
                    return "passed"
            except (OSError,ValueError):
                pass
        data=candidate.read_bytes()
        require(hashlib.sha256(data).hexdigest()==pin["archive"],"archive binding")
        reason="hold_archive"
        budget=[192*1024*1024]
        outer=members(data,budget)
        reason="hold_wheel"
        name,=[p for p in outer if p.endswith(".whl") and hashlib.sha256(outer[p]).hexdigest()==pin["wheel"]]
        require(name.split("/")[-1].split("-")[1]==ver,"filename")
        inner=members(outer[name],budget)
        wheel_check(inner,ver)
        parts=dict(outer,**{"wheel:"+p:b for p,b in inner.items()})
        reason="hold_python"
        for p,src in parts.items():
            if p.lower().endswith(".py"):
                syntax(src)
        reason="hold_links"
        linked_files(parts,links)
        reason="hold_changed"
        require(stamp==snapshot() and raw==binding.read_bytes(),"changed")
        if cache:
            require(not cache.is_symlink() and cache.resolve()==cache,"local cache")
            native.save(cache,dict(key=key,status="passed"))
        return "passed"
    except Exception:
        return reason


def stopped(folder):
    return any((folder.parent/name).exists() for name in ("STOP","STOP-engine"))


def proof_key(identity,row,links):
    return audit.fingerprint([sha(Path(__file__).resolve()),identity["archive"],row["version"],
                              row["sealed"],row["rule"],sha(identity["binding"]),links])


def before_install(folder,identity,row,links):
    """Only the separate build command writes a proof. Observing a package cannot backfill one."""
    try:
        p=folder/"preflight-proof.json"
        if (identity["preflight"]=="passed" and row["direct_links"]==2 and identity.get("first_install")
                and p.is_file() and p.resolve()==p and p.stat().st_size<=1024):
            doc=audit.decode(p.read_bytes())
            if (doc["key"]==proof_key(identity,row,links)
                    and row["sealed"]<=iso(doc["at"])<identity["first_install"]):
                return True
    except (ValueError,OSError,TypeError,KeyError,AttributeError,RecursionError,OverflowError):
        pass
    return None


def main():
    import argparse
    parser=argparse.ArgumentParser(description="Static checks for approved local development files")
    sub=parser.add_subparsers(dest="action",required=True)
    sub.add_parser("source").add_argument("files",nargs="+",type=Path)
    gate=sub.add_parser("preflight")
    gate.add_argument("archive",type=Path)
    gate.add_argument("--profile",type=Path,required=True)
    args=parser.parse_args()
    result="hold_python" if args.action=="source" else "hold_binding"
    try:
        if args.action=="source":
            for p in args.files:
                require(p.is_file() and not p.is_symlink() and p.suffix==".py"
                        and p.stat().st_size<=4*1024*1024,"source")
                syntax(p.read_bytes())
            result="passed"
        else:
            p=args.profile.absolute()
            require(p.name=="local.json" and p.is_file() and p.resolve()==p and p.stat().st_size<=65536
                    and not args.archive.is_symlink() and not stopped(p.parent),"local inputs")
            cfg=audit.decode(p.read_bytes())
            require(cfg["role"]=="engine" and set(cfg["scope"]["roots"])=={"engine"},"role")
            candidate=args.archive.resolve(strict=True)
            identity={}
            row=evidence(Path(cfg["bundle"]).resolve(strict=True),cfg["layout"],candidate,identity=identity)
            require(row["sealed"] and row["rule"],"unsealed")
            links=cfg.get("preflight_links")
            checked=inspect_package(identity,row["version"],links)
            if checked=="passed" and not identity.get("first_install"):
                proof=p.parent/"preflight-proof.json"
                require(not proof.is_symlink() and not stopped(p.parent),"paused")
                at=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")
                require(row["sealed"]<=at,"clock")
                native.save(proof,dict(at=at,key=proof_key(identity,row,links)))
            require(not stopped(p.parent),"paused")
            result=checked
    except Exception:
        pass
    print(json.dumps({args.action:result}))
    return 0 if result=="passed" else 1


if __name__=="__main__":
    sys.exit(main())
