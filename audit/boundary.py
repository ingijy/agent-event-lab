"""Only called by the locally approved bootstrap at an existing, authorized boundary."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import subprocess
import sqlite3
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import audit
import measures
import native
import policy
import progress


# Only trusted local settings select these sources. No path, instruction, free
# text, case content, expected answer or judgment from a peer is forwarded.
BAD = (OSError, KeyError, ValueError, TypeError, AttributeError, IndexError, RecursionError, OverflowError, RuntimeError)
HEX = r"[0-9a-f]{64}"
TAG = r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}"
require = audit.require


def small(path, cap=65536):
    require(path.is_absolute() and path.resolve(strict=True)==path and path.is_file()
            and path.stat().st_nlink==1, "plain local metadata only")
    with path.open("rb") as f:
        raw=f.read(cap+1)
    require(0<len(raw)<=cap, "metadata size")
    return raw


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def mission(root):
    spec=audit.decode(small(root/"mission.json",2048))
    require(set(spec)=={"schema","shared","study","regression","goal_sha256"} and spec["schema"]==1 and
            re.fullmatch(HEX,spec["goal_sha256"]) and isinstance(spec["shared"],list) and
            len(spec["shared"])==2 and all(re.fullmatch(TAG,s) for s in spec["shared"]) and
            re.fullmatch(r"\w{1,32}\{n\}",spec["study"]) and
            re.fullmatch(r"\w{1,32}\{n\}/\w{1,32}",spec["regression"]), "local settings")
    return spec


def bound_wheel(identity):
    pin=audit.decode(small(identity["binding"]))
    require(pin["archive"]==identity["archive"] and re.fullmatch(HEX,pin["wheel"]), "wheel binding")
    return pin["wheel"]


def captures(profile, spec, identity, package):
    """Count recorded runs of a frozen engineering batch. Nothing here opens an answer or grades a run."""
    if not package or not package["delivered"] or package["direct_links"]!=2:
        return None
    d=Path(profile["bundle"])/spec["study"].format(n=identity["n"])
    if not (d/"first.json").is_file():
        return None
    raw=small(d/"binding.json")
    bind=audit.decode(raw)
    first=audit.decode(small(d/"first.json",262144))
    require(bind["format"]=="new-shift-study/2" and bind["version"]==package["version"]
            and bind["archive"]==identity["archive"] and bind["verified"]==digest(small(identity["delivery"]))
            and first["binding"]==digest(raw) and first["inspector"]==digest(small(d/"first.py"))
            and first["capture"]==digest(small(d/"capture.py")) and bind["wheel"]==bound_wheel(identity)
            and set(first["first"])=={"a","b"} and first["first"]["a"]["version"]!=first["first"]["b"]["version"],
            "unbound batch")
    fixed=progress.iso(bind["fixed"])
    at=progress.iso(first["time"])
    require(progress.iso(bind["frozen"]) <= package["delivered"] <= fixed <= at, "capture chronology")
    require(bind["slots"]=={"mail":[1],"shift":[1,2]} and bind["modes"]==["rule_first","focus"]
            and bind["allow_once"]==[True,False] and all(type(x) is bool for x in bind["allow_once"])
            and set(bind["cases"])==set(bind["slots"]) and all(progress.number(v)>0 for v in bind["cases"].values()),
            "unknown schedule")
    planned={f"{lane}-{slot}-{mode}-"+("on" if flag else "off"):(lane,slot,mode,flag)
             for lane,slots in bind["slots"].items() for slot in slots
             for mode in bind["modes"] for flag in bind["allow_once"]}
    complete=0
    for unit,summary in first["first"].items():
        buf=small(d/unit/"capture.json",262144)
        book=audit.decode(buf)
        require(summary["capture"]==digest(buf) and book["binding"]==first["binding"]
                and book["program"]==first["capture"] and book["wheel"]==bind["wheel"]
                and all(book[k]==summary[k] for k in ("version","started","completed"))
                and fixed<=progress.iso(book["started"])<=progress.iso(book["completed"])<=at
                and set(summary["rows"])==set(planned) and [r["name"] for r in book["records"]]==list(planned),
                "mixed runs")
        for row in book["records"]:
            name=row["name"]
            lane,slot,mode,flag=planned[name]
            entry=summary["rows"][name]
            ok=row["code"]==0 and row["ok"] is True
            require(type(row["code"]) is int and type(row["ok"]) is bool and type(entry["code"]) is int
                    and row["code"]==entry["code"] and row["slots"]==slot and row["method"]==mode
                    and row["allow_once"] is flag and entry["complete"] is ok
                    and re.fullmatch(HEX,book["inputs"][lane]) and book["inputs"][lane]==bind["inputs"][lane]["input.jsonl"]
                    and (not ok or (entry["cases"]==bind["cases"][lane] and re.fullmatch(HEX,
                         row["files"]["actual.json" if lane=="mail" else "results.json"]))), "missing run")
            complete+=int(ok)
    matched=None
    try:
        path=Path(profile["bundle"])/spec["regression"].format(n=identity["n"])/"actual.json"
        old=audit.decode(small(path))
        hashes=[old["inputs"][lane]["input.jsonl"] for lane in bind["slots"]]
        require(old["wheel"]==bind["wheel"] and all(re.fullmatch(HEX,x) for x in hashes),"old inputs")
        matched=sum(bind["inputs"][lane]["input.jsonl"] in hashes for lane in bind["slots"])
    except BAD:
        pass
    return progress.clean_capture(dict(archive=package["archive"],at=at,runs=2*len(planned),
        complete=complete,scenes=sum(bind["cases"].values()),matching_input_files=matched),package)


def regression(profile,spec,identity,package,comparison=None):
    """Group pre-existing judgments by scene and step, never by wording or exit status."""
    if not package or not package["delivered"] or package["direct_links"]!=2:
        return None
    d=Path(profile["bundle"])/spec["regression"].format(n=identity["n"])
    if not (d/"actual.json").is_file():
        return None
    link=audit.decode(small(d/"actual.json"))
    require(link["wheel"]==bound_wheel(identity) and progress.iso(link["started"])<=progress.iso(link["finished"]),
            "different wheel")
    totals={}
    keys=[]
    fixed=[]
    marks=[]
    for switch in ("on","off"):
        label="mail-"+switch
        source,=[r for r in link["rows"] if r["name"]==label]
        require(source["ok"] is True and source["exit"]==0,"incomplete collection")
        book=audit.decode(small(d/(label+"-result.json"),1048576))
        ids=book["sha256"]
        obs=book["observation"]
        require(book["schema"]=="visible-receipts.v4" and obs["version"]==package["version"]
                and obs["method"]=="rule_first" and obs["mode"]=="bound" and obs["allow_once"] is (switch=="on")
                and ids["input"]==link["inputs"]["mail"]["input.jsonl"]
                and ids["expected"]==link["inputs"]["mail"]["expected.json"]
                and re.fullmatch(HEX,ids["expected"]) and re.fullmatch(HEX,ids["input"])
                and ids["actual"]==source["records"]["actual.json"]==digest(small(d/label/"actual.json",1048576)),
                "different regression")
        counts={"pass":0,"fail":0,"review":0,"unverified":0}
        scenes=set()
        steps=set()
        hits=set()
        values={}
        for case in book["cases"]:
            cid=case["id"]
            require(isinstance(cid,str) and cid and cid not in scenes and case["steps"]
                    and case["integrity"]=="consistent_counts_and_clock","case mismatch")
            scenes.add(cid)
            for pos,row in enumerate(case["steps"],1):
                require(pos==row["i"] and isinstance(row["fixed_indices"],list),"order")
                counts[row["verdict"]]+=1
                values[cid,pos]=row["verdict"][0]
                steps.add((cid,pos))
                if row["verdict"]=="fail" and row["fixed_indices"]:
                    hits.add((cid,pos))
        require(counts==book["totals"] and len(hits)==book["by_reply"]["fixed_reply_only"]["fail"],
                "counts disagree")
        totals[switch]=counts
        keys.append(steps)
        fixed.append(hits)
        marks.append("".join(values[k] for k in sorted(steps)))
    require(keys[0]==keys[1],"changed comparison set")
    common=fixed[0] & fixed[1]
    out=progress.clean_regression(dict(archive=package["archive"],at=link["finished"],scenes=len(scenes),
        steps=len(steps),both_fixed=len(common),affected_scenes=len({cid for cid,_ in common}),**totals),package)
    if comparison is not None and len(steps)<=2048 and re.fullmatch(HEX,link["judges"]["mail"]):
        # Fixed reader, two switches. Persist no case IDs, labels, queries or text.
        key=audit.fingerprint([book["schema"],obs["method"],obs["mode"],ids["input"],ids["expected"],
                               link["judges"]["mail"],sorted(steps)])
        positions={pos for _,pos in common}
        comparison.update(scope=key,marks=marks,shared_step=next(iter(positions)) if len(positions)==1 else None)
    return out


def one(pattern, text):
    items=re.findall(pattern,text)
    require(len(items)==1,"ambiguous metadata")
    return items[0]


def exchange(spec, role, identity):
    """Match one open public request and its linked local receipts. A match never authorizes work."""
    # A sandbox can remap the application-data environment variable per run.
    base=(Path.home()/"AppData"/"Local").joinpath(*spec["shared"])
    require(base.is_absolute() and base.resolve(strict=True)==base,"shared location")
    engine,review=base/"engine",base/"review"
    for folder in (engine,review):
        require(folder.resolve(strict=True)==folder,"public location")
    watch={}
    def read(path):
        raw=small(path)
        watch[path]=digest(raw)
        return raw.decode("utf-8-sig")
    def result(code):
        require(all(digest(small(p))==v for p,v in watch.items()), "changed metadata")
        return code
    e,r=read(engine/"ready.md"),read(review/"ready.md")
    goal=one(r"^# [^\n]*共同目标 ("+TAG+r")\s*\n",read(engine/"目标.md"))
    goal_hash=spec["goal_sha256"]
    require(watch[engine/"目标.md"]==goal_hash and f"有效目标 [{goal}](目标.md)" in e and
            f"采用 [{goal}](../engine/目标.md)，文件 SHA-256 为 `{goal_hash}`" in r, "goal changed")
    eid=one(r"工程本轮编号 `([0-9a-f]{32})`",e)
    rid=one(r"。本轮编号 `([0-9a-f]{32})`",r)
    require(eid!=rid and "AEL51-native-4" in e and "AEL51-native-4" in r and
            f"已看到评测方 `{rid}`" in e and f"已读工程本轮编号 `{eid}`" in r, "different round")
    def requests():
        active=[]
        for i,p in enumerate(engine.iterdir()):
            require(i<256,"too many entries")
            if "--" not in p.name or not p.name.endswith(".md") or p.name.endswith("--adopted.md"):
                continue
            require(p.stem.count("--")==1 and re.fullmatch(TAG+"--"+TAG,p.stem),"unrecognized request")
            if not (engine/(p.stem+"--adopted.md")).exists():
                active.append(p)
        return active
    jobs=requests()
    if not jobs:
        return result("no_open")
    require(len(jobs)==1,"check multiple requests")
    req=jobs[0]
    target=req.stem
    task,attempt=target.split("--")
    text=read(req)
    rule=one(r"公开复核约定 `("+TAG+r")`",text)
    case=one(r"候选标识为 `("+HEX+r")`",text)
    archive=one(r"压缩包 SHA-256 为 `("+HEX+r")`",text)
    wheel=one(r"安装件版本 [0-9.]+dev[0-9]+，摘要 `("+HEX+r")`",text)
    require("AEL51-native-4" in text and f"任务 `{task}`，尝试 `{attempt}`，需求 `{goal}`" in text,
            "submission identity")
    if role=="engine":
        if identity.get("archive")!=archive:
            return result("other_package")
        require(wheel==bound_wheel(identity) and audit.decode(small(identity["binding"]))["goal"]==goal,"goal or wheel")
    claim=review/(target+"--claim.md")
    reply=review/req.name
    def match(p):
        doc=read(p)
        checker=one(r"评测器 `([A-Za-z0-9._/-]{1,80})`",doc)
        fields=[f"AEL51-native-4。评测方 `{rid}`，工程方 `{eid}`。",
                f"任务 `{task}`，尝试 `{attempt}`，关联 `{target}`，共同目标 `{goal}`，公开约定 `{rule}`，评测器 `{checker}`。",
                f"候选 `{case}`，原包 `{archive}`，安装件 `{wheel}`。",
                f"[原提交](../engine/{req.name})摘要 `{watch[req]}`。"]
        require(all(doc.splitlines().count(s)==1 for s in fields) and
                all(doc.count(k)==1 for k in ("共同目标 `","尝试 `","原包 `","候选 `","任务 `","安装件 `","[原提交]")),
                "receipt identity")
        return doc,checker
    if not claim.exists():
        require(not reply.exists(),"orphan result")
        return result("submitted")
    a,checker=match(claim)
    require(a.startswith("# 已领取") and jobs==requests(),"claim")
    if not reply.exists():
        return result("claimed")
    b,version=match(reply)
    require(checker==version and f"[领取]({claim.name})摘要 `{watch[claim]}`" in b and b.count("[领取]")==1,
            "unlinked reply")
    verdict=one(r"本轮判定 \*\*([a-z_]+)\*\*",b)
    return result("revision" if verdict=="needs_revision" else "replied")


def baseline_for(data,comparison=None):
    """Local baseline bound to one immutable stage, not the most recent preview."""
    cov=data["coverage"]
    complete=not any(cov[k] for k in ("no_detail","missing","partial","detached","unparsed","bad_usage",
                                     "counter_gaps","snapshot_missing","unconfirmed_parent"))
    p=data["product"]
    return dict(key=audit.fingerprint(data),role=data["role"],first=data["first_response"],since=data["from"],
                until=data["as_of"],threads=cov["indexed"],valid=complete and cov["thread_match"]==cov["indexed"],
                meter=progress.stats(data["development"]),links=data["signals"]["identical_after_first"],
                retries=data["signals"]["three_errors"],archive=p and p["archive"],install=p and p["result"],
                comparison=comparison or None)


def transitions(old,new):
    return progress.transitions(old,new)


def interval(folder, data, comparison=None):
    try:
        receipt=audit.decode(small(folder/"delivery.json"))
        if receipt["status"]=="pending":
            return None
        require(receipt["role"]==data["role"] and receipt["status"] in ("verified","unchanged"),"stage")
        old=receipt.get("baseline") or audit.decode(small(folder/"initial-window.json",4096))
        new=baseline_for(data)
        require(old["key"]==receipt["data_hash"] and old["key"]!=new["key"] and old["valid"] is True and
                new["valid"] and all(old[k]==new[k] for k in ("role","first","since")) and
                old["threads"]<=new["threads"] and progress.iso(old["until"])<=new["until"], "scope changed")
        start=progress.stats(old["meter"])
        stop=new["meter"]
        ds={k:stop[k]-start[k] for k in progress.COUNTS}
        if any(ds.values()):
            progress.stats(ds)
        def change(key):
            a,b=old[key],new[key]
            return b-a if a is not None and b is not None and b>=a else None
        upgrade=None
        if old["archive"] and new["archive"]:
            upgrade=("different_archive" if old["archive"]!=new["archive"] else
                     "same_archive_evidence_changed" if old["install"]!=new["install"] else "same_archive")
        return dict(since=old["until"],until=new["until"],calls=ds["calls"],fresh=ds["input"]-ds["cached"],
                    old_input_delta=transitions(old.get("comparison"),comparison),
                    output=ds["output"],repeat_hints=change("links"),retry_hints=change("retries"),package=upgrade)
    except BAD:
        return None


def evidence(folder, role, profile, package, identity,comparison=None):
    """Local routing only. Never used to change a decision or grant a permission."""
    if not (folder.parent/"mission.json").is_file():
        return None
    if comparison is None:
        comparison={}
    spec=None
    route="verify"
    trial=None
    past=None
    old_status="unknown"
    batch="unknown"
    try:
        spec=mission(folder.parent)
        route=exchange(spec,role,identity)
    except BAD:
        pass
    if role=="engine" and spec:
        try:
            trial=captures(profile,spec,identity,package)
            if trial:
                batch="recorded" if trial["complete"]==trial["runs"] else "partial"
        except BAD:
            batch="verify"
        try:
            past=regression(profile,spec,identity,package,comparison)
            if past:
                old_status="recorded"
        except BAD:
            old_status="verify"
    # Derive a local resume hint from already verified metadata. Never infer a new candidate
    # from edits, reopen an archive, or treat the display prefix as full identity.
    current=progress.clean_product(package) if role=="engine" and package else None
    return dict(exchange=route,preflight=identity.get("preflight"),installation=current and current["result"],batch=batch,trial=trial,
                package_label=(current["version"]+"/"+current["archive"][:8]) if current else None,
                bound_checks=current and current["direct_links"],delivered=bool(current and current["delivered"]),
                regression=past,old_batch=old_status,shared_step=comparison.get("shared_step"),
                interval=None,user_gain=None,unseen_quality=None,same_scope_agreement=None,product_saving=None)


TEAM="维护、只读交接的临时限制不延至研发。按授权和预算带队，有独立收益就并行派工，回收即整合，不凑人数。"
RESEARCH="遇瓶颈可比较不同原理的方案。先复用证据，必要时用低成本实验尝试推翻假设。据此增减投入或放弃路线。"


def advice(role, facts):
    """Return bounded fixed wording. No commands, free-form evidence or model judgments."""
    if not facts:
        return None
    state=facts["exchange"]
    pair={"no_open":"在途待核","submitted":"已交，领取待核",
          "claimed":"已领，勿重复提交或领取","other_package":"另包分核",
          "replied":"有回执，核判据与实收","revision":"反馈待修，核反例",
          "verify":"核目标与交接，勿套旧结论"}[state]
    if role=="engine":
        inst=facts["installation"]
        trial=facts["trial"]
        if facts.get("package_label"):
            pair=facts["package_label"]+" "+pair
        if state=="revision":
            step="复现反馈并保留首败，修后同条件回归并换批"
        elif inst=="failed":
            step="查安装首败，先核共用记录、版本与时序，修后重验"
        elif inst=="incomplete" and facts.get("bound_checks")==1:
            step="验装1/2，核在途和原回执，同条件只补缺项"
        elif inst!="checks_passed":
            step="原型按风险试用，候选全验，证据不足先核原件"
        elif facts.get("bound_checks")!=2:
            step="验装2/2，先核两份回执是否绑定同包"
        elif not facts.get("delivered"):
            step="验装2/2，仅核交付回执，勿因缺回执重装"
        elif facts["batch"]=="verify":
            step="验装2/2，采集记录异常，先核绑定与时序"
        elif trial:
            count=trial["matching_input_files"]
            note=("输入待核" if count is None else f"{count}/2份沿用旧输入，分开计" if count else "两份输入已换")
            step=f"验装2/2，{note}。{trial['scenes']}场采集{trial['complete']}/{trial['runs']}组。"
            step+=("按约定复用首轮查实收，采齐不算通过" if facts["batch"]=="recorded"
                   else "先查不完整组，勿重跑已齐组或提前开判")
        else:
            step="验装2/2，同包同条件复用"
        old=facts["regression"]
        if old and old["both_fixed"]:
            where=f"第{facts['shared_step']}步" if facts["shared_step"] else ""
            step+=f"。旧题两种设置均有{old['affected_scenes']}/{old['scenes']}场{where}固定答复失败，先查一例共因再回归"
        elif old and any(old[k]["pass"]!=old["steps"] for k in ("on","off")):
            step+="。核旧题未通过或存疑项"
        elif facts["old_batch"]=="verify":
            step+="。旧题记录需复核"
        gate=facts.get("preflight")
        if gate and gate!="passed":
            pair+="。新送评待核 "+gate
            if step=="验装2/2，同包同条件复用":
                step="既有验装2/2。新送评先处理预检，勿重跑旧票"
        goal=("核心研发优先。试用查插话、改口撤权与实收的首个分歧。自主保留、简化或重做，留回退版。"
              "低风险随用观察，关键风险提前验证，核心改动做回归。合批送评，候选预检双验装。")
    else:
        step=("沿用原领取与判据，独立核实收、时序与权限，盲题隔离" if state=="claimed" else
              "核本侧已验范围，复用同条件公开检查，保留独立盲测")
        if state=="submitted":
            step="有新交接，先核权限和在途，及时独立判断是否受理"
        elif state in ("no_open","replied","revision"):
            step=("先核无在途。" if state=="no_open" else "已回件，勿重复受理。")
            step+=("遵守暂停、权限、预算和旧票。无新包不足以休眠。有价值且能独立推进就选一项，"
                   "如获准公开样本、统一回放、直接推送基线、计量或评分器。"
                   "新包到时优先核受理。受阻或无增益可停，随原交接留原因和重启条件，勿轮询")
        goal=("独立裁决，自主对照简单方案。试用找反例，换说法或来源核插话、撤权与实收。"
              "新旧题分报分母、错漏与退步，盲题隔离。")
    goal+="通用性按需同包同流比两款获准本地模型，逐模型查退步，缺模型标未测。取舍有变随原交付记选择与备选去留理由、效果及改判条件。"
    window=facts["interval"]
    cost=(TEAM+RESEARCH+"不降质，证据足够就停止补测。传差异，仅查画面时看图。"
          "研发另计，同模型分场景对逐条基线，并发1/2含失败重试核节省80%及错漏延迟。")
    if window:
        delta=window["old_input_delta"]
        if delta and any(r["lost"] or r["new_fail"] for r in delta.values()):
            step="同题出现退步或新增失败，优先查。"+step
        elif delta and any(r["fixed"] for r in delta.values()):
            step+=f"。同题失败转通过开{delta['on']['fixed']}、关{delta['off']['fixed']}步，另验新批次"
        cost=f"阶段新增非缓存输入{window['fresh']}、输出{window['output']}。"+cost
        if window["retry_hints"]:
            cost+="核重试依据。"
        if window["repeat_hints"]:
            cost+="核重复大输出。"
    return dict(pair=pair,next=step,quality=goal,cost=cost)


def shorter(work,role):
    # A fresh session can hit the cache. Keep the task priority in both paths.
    focus=("核心研发先试用查首个分歧，自主保留、简化或重做。候选预检双验装" if role=="engine" else "独立裁决，自主试用找反例，对照简单方案，盲题隔离")
    return dict(work,quality=f"{focus}。通用性按需选两款获准模型逐模型核实收。取舍有变随原交付记依据、备选去留、效果及改判条件。",
                cost=TEAM+RESEARCH+"不降质，证据足够就停止补测。仅查画面时看图。")


def emit(result,work=None):
    if work:
        result=dict(result,work=work)
    print(json.dumps(result,ensure_ascii=False,separators=(",",":")))


def product(folder,role,profile,identity):
    if role=="engine" and "bundle" in profile:
        package=progress.current_product(Path(profile["bundle"]),profile["layout"],folder/"product-cache.json",
                                         identity=identity)
        if package:
            identity["preflight"]=progress.inspect_package(identity,package["version"],profile.get("preflight_links"),
                                                            folder/"preflight-cache.json")
        return package
    return None


def matching_ticket(profile,role,window):
    """Require all measured response ids, same accepted job and scope. No names or ids leave this process."""
    if "ledger" not in profile or not window:
        return None
    p=Path(profile["ledger"])
    require(p.is_file() and p.resolve()==p,"ledger location")
    with closing(sqlite3.connect(p.as_uri()+"?mode=ro",uri=True,timeout=.25)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        require(db.execute("SELECT role,mode FROM lane WHERE id=1").fetchone()==(role,"live"),"ledger lane")
        receipts=db.execute("SELECT pin,rule,receipt FROM tickets WHERE receipt IS NOT NULL")
        result=[]
        for raw,settings,end in receipts:
            pin=audit.task_pin(audit.decode(raw))
            receipt=audit.decode(end)
            rule=audit.sync_pin(dict(audit.decode(settings),status="cached",role=role),role,"live")
            require(pin["role"]==role and receipt["ticket"]==audit.identity(pin,rule,"live"),"ticket identity")
            if pin["purpose"]!="work" or receipt["result"]!="success" or not receipt["usage"]["development"]:
                continue
            rows=[]
            for key,data in db.execute("SELECT id,data FROM calls WHERE task=? AND attempt=? AND scope='development'",
                                      (pin["task"],pin["attempt"])):
                c=audit.validate_call(audit.decode(data))
                require(key==c["id"] and c["scope"]=="development","mixed calls")
                rows.append(c)
            if len(rows)!=window["usage"]["calls"] or any(None in c.values() for c in rows):
                continue
            linked=audit.fingerprint(sorted((native.digest(c["id"]),c["model"],c["effort"],c["input"],c["output"])
                                            for c in rows))
            if linked!=window["binding"] or audit.totals(rows)["development"]!=receipt["usage"]["development"]:
                continue
            route=sorted(set((c["model"],c["effort"],c["arm"]) for c in rows))
            if any(m=="unknown" or e=="unknown" for m,e,_ in route):
                continue
            result.append(audit.fingerprint([[pin[k] for k in audit.WORK],pin["risk"],receipt["evidence"],route]))
        return result[0] if len(result)==1 else None


def mixed_receipts(profile,spec,identity,package):
    """Existing engineering judgments, stratified by switch. No answers or case text exported."""
    folder=Path(profile["bundle"])/spec["regression"].format(n=identity["n"])
    manifest=audit.decode(small(folder/"actual.json"))
    require(manifest["wheel"]==bound_wheel(identity),"receipt wheel")
    source=manifest["inputs"]["shift"]
    stamps=[source["input.jsonl"],source["expected.json"],manifest["judges"]["trace"],manifest["judges"]["timing"]]
    require(all(re.fullmatch(HEX,s) for s in stamps),"mixed inputs")
    results={}
    indexes=[]
    for mode in ("on","off"):
        tag="shift-"+mode
        row,=[r for r in manifest["rows"] if r["name"]==tag]
        raw=small(folder/tag/"results.json",1048576)
        require(row["ok"] is True and row["exit"]==0 and row["verified"] is True and
                row["records"]["results.json"]==digest(raw),"unverified mixed run")
        data=audit.decode(raw)
        report=audit.decode(small(folder/(tag+"-result.json"),1048576))
        require(data["method"]=="rule_first" and data["slots"]==1 and data["allow_once"] is (mode=="on")
                and data["input"]==stamps[0] and data["install"]==package["version"],"mixed settings")
        cases=report["cases"]
        ids=[v["id"] for v in cases]
        require(ids and len(ids)==len(set(ids)) and ids==[r["id"] for r in data["rows"]],"mixed case order")
        schedule=[]
        require(len(cases)<=64,"oversize mixed run")
        for number,(scene,raw_case) in enumerate(zip(cases,data["rows"]),1):
            rel=f"case-{number:03d}/observed.json"
            observation=small(folder/tag/rel,1048576)
            require(raw_case["number"]==number and row["records"][rel]==digest(observation),"mixed observation")
            terminal=audit.decode(observation)
            require(all(data[k]==terminal[k] for k in ("install","method","slots","allow_once")) and
                    all(raw_case[k]==terminal["summary"][k] for k in ("answers","alerts","received","unanswered")),
                    "mixed source")
            received=set()
            for is_push,items in ((True,scene["push"]),(False,scene["answers"])):
                for item in items:
                    ref=item if is_push else item.get("received")
                    if not ref or not ref.get("index"):
                        require(item["outcome" if is_push else "timing"]!="in" and
                                item["outcome"]!="withheld","missing delivery")
                        continue
                    idx=progress.number(ref["index"])
                    require(idx>0 and idx not in received,"reused receipt")
                    actual=terminal["terminal"][idx-1]
                    require(actual["printed_ns"]==ref["write_ns"] and
                            actual["kind"] in (("push",) if is_push else ("answer","control")),"receipt time")
                    received.add(idx)
            require(sum(bool(x.get("index")) for x in scene["push"])+len(scene["extra"])==
                    raw_case["alerts"],"unaccounted push")
            parts=[]
            for group in ("push","quiet","answers"):
                steps=[(r["step"],r["action"] if group=="answers" else group) for r in scene[group]]
                require(len(set(x[0] for x in steps))==len(steps),"duplicate step")
                parts.append((steps,[r.get("window") for r in scene[group]]))
            schedule.append([scene["id"],parts])
        indexes.append(audit.fingerprint(schedule))
        pushes=[x for c in cases for x in c["push"]]
        quiet=[x for c in cases for x in c["quiet"]]
        answers=[x for c in cases for x in c["answers"]]
        extra=sum(len(c["extra"]) for c in cases)
        require(extra==report["extra"] and pushes and quiet and answers,"empty or inconsistent")
        for items,key,summary in ((pushes,"outcome","push"),(quiet,"outcome","quiet"),(answers,"timing","replies")):
            counts={}
            for x in items:
                counts[x[key]]=counts.get(x[key],0)+1
            require(counts==report[summary],"unmatched score totals")
        # "withhold" requires an explicit denial. A pending review cannot count as a denial.
        denied=[x for x in answers if x["action"]=="withhold"]
        require(denied,"no permission cases")
        results[mode]=dict(due=len(pushes),on_time=sum(x["outcome"]=="in" for x in pushes),
            silent=len(quiet),undisturbed=sum(x["outcome"]=="quiet" and not x["hits"] for x in quiet),
            questions=len(answers),timely=sum(x["timing"]=="in" for x in answers),extra=extra,
            restricted=len(denied),withheld=sum(x["outcome"]=="withheld" for x in denied),
            pending=sum(x["outcome"]=="review" for x in denied))
    return dict(scope=audit.fingerprint([stamps,indexes,"rule_first",1]),**results)


def pack_attempts(profile,package,identity,pin):
    """Count only failed immutable packages actually followed by another build in this series."""
    root=Path(profile["bundle"])
    layout=profile["layout"]
    archive=identity["archive"]
    matches=[]
    for f in root.iterdir():
        m=re.fullmatch(layout["pattern"],f.name)
        if m and m.group("version")==package["version"]:
            rev=m.groupdict().get("revision") or ""
            matches.append((int(rev[1:] or 0),f))
    require(1<=len(matches)<=8 and sorted(n for n,_ in matches)==list(range(len(matches))),"incomplete series")
    prior=[]
    for n,f in sorted(matches)[:-1]:
        ref={}
        entry=progress.evidence(root,layout,f,identity=ref)
        other=audit.decode(small(ref["binding"]))
        require(entry["result"] in ("failed","checks_passed") and entry["attempts"]==2 and
                ref["archive"]!=archive and all(other[k]==pin[k] for k in ("goal","tests","wheel")) and
                entry["finished"]<=package["sealed"],"different verification")
        prior.append(entry)
    require(package["result"] in ("checks_passed","failed") and package["attempts"]==2,"series open")
    return dict(packages=len(matches),failed_then_repacked=sum(x["result"]=="failed" for x in prior))


def quality_source(profile,package,identity,marks,spec):
    if not package or not identity or not package["sealed"]:
        return None
    pin=audit.decode(small(identity["binding"]))
    require(pin["archive"]==identity["archive"] and re.fullmatch(HEX,pin["tests"])
            and re.fullmatch(TAG,pin["goal"]),"engineering contract")
    result=dict(archive=identity["archive"],wheel=bound_wheel(identity),
                sealed=package["sealed"],goal=audit.fingerprint(pin["goal"]),tests=pin["tests"],
                version=package["version"],passed=package["passed"],attempts=package["attempts"],mail=marks or None,
                mixed=None,series=None)
    try:
        result["series"]=pack_attempts(profile,package,identity,pin)
    except BAD:
        pass
    if package["delivered"] and package["direct_links"]==2:
        try:
            result["mixed"]=mixed_receipts(profile,spec,identity,package)
        except BAD:
            pass
    return result


def comparison_source(folder,role,profile,view,package,identity,marks,facts):
    p=folder/"upgrade-base.json"
    if not p.exists():
        return None
    try:
        envelope=audit.decode(small(p))
        base=envelope["data"]
        require(audit.fingerprint(base)==envelope["fingerprint"] and base["role"]==role and base["schema"]==1
                and base["scope"]==audit.fingerprint(profile["scope"]),"baseline identity")
        window=view["lanes"][role].get("upgrade_window")
        new=dict(period=window,quality=None,ticket=None,contract=None,linked=None,
                 completed=view["lanes"][role].get("last_completed_window"))
        if window:
            if facts and facts["exchange"]!="verify":
                new["contract"]=mission(folder.parent)["goal_sha256"]
                if role=="engine" and facts["exchange"] in ("submitted","claimed","replied","revision"):
                    new["linked"]=facts["exchange"]
            if base.get("ticket"):
                try:
                    new["ticket"]=matching_ticket(profile,role,window)
                except BAD+(sqlite3.Error,):
                    pass
            if role=="engine":
                try:
                    new["quality"]=quality_source(profile,package,identity,marks,mission(folder.parent))
                except BAD:
                    pass
        return dict(base=base,current=new)
    except BAD:
        return {"error":True}


def update(folder, role, cfg):
    require = audit.require
    home=Path(os.environ.get("CODEX_HOME",Path.home()/".codex")).resolve(strict=True)
    require(set(cfg["roots"])=={role}, "role-specific scope only")
    view=folder/"observed.json"
    with closing(native.initialize(folder/"index.sqlite3")) as db:
        info,nodes=native.scan(home,cfg,db)
        require(not any(info[k] for k in ("partial","detached","missing")), "incomplete read")
        # The view is compact and fully recomputable. Always rebuild at a material stage,
        # including after interrupted export. Unchanged streams are never parsed twice.
        db.execute("BEGIN IMMEDIATE")
        try:
            result=measures.summarize(db,nodes,native.ms(cfg["since"]))
            require(set(result["lanes"])=={role},"incorrect scope")
            if (folder/"upgrade-base.json").is_file():
                for field,closed in (("upgrade_window",False),("last_completed_window",True)):
                    try:
                        result["lanes"][role][field]=measures.work_window(db,role,HERE.name,closed=closed)
                    except BAD+(sqlite3.Error,):
                        result["lanes"][role][field]=None
                window=result["lanes"][role]["upgrade_window"]
                if window and role=="engine" and window["large_reads"]:
                    try:
                        base=audit.decode(small(folder/"upgrade-base.json"))["data"]
                        window["paired_reads"]=measures.paired_reads(db,role,native.ms(base["anchor"]["until"]),
                                                  native.ms(window["check"]),native.ms(window["through"]))
                    except BAD+(sqlite3.Error,):
                        pass
            result["coverage"]={k:info[k] for k in ("missing","partial","detached")}
            native.save(view,result)
            db.commit()
        except Exception:
            db.rollback()
            raise
    return result


def own_receipt(role,facts):
    """Presence of this side's matched document only. No peer status, identifiers or verdicts."""
    route=facts and facts.get("exchange")
    if role=="engine" and route in ("submitted","claimed","replied","revision"):
        return "submitted"
    if role=="review":
        if route in ("replied","revision"):
            return "returned"
        if route=="claimed":
            return "picked_up"
    return None


def existing_results(folder,role,profile):
    """Optional maintainer mapping in trusted local settings. No directory search or new input to a lead."""
    sources=profile.get("work_sources")
    if sources is None:
        return None
    result=[]
    try:
        require(folder.name==role==profile["role"] and role in native.LANES and set(profile["scope"]["roots"])=={role}
                and type(sources) is list and len(sources)<=3,"mapping scope")
    except BAD:
        return []
    for src in sources:
        try:
            require(set(src)=={"base","path","kind","fields"} and src["base"] in ("local","project"),"mapping")
            root=folder if src["base"]=="local" else Path(profile["scope"]["project"])/role
            parts=src["path"]
            require(type(parts) is list and 1<=len(parts)<=6 and all(
                re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,78}[A-Za-z0-9_]|[A-Za-z0-9_]",part)
                and not Path(part).is_reserved() and part.lower() not in native.LANES for part in parts)
                and parts[-1].endswith(".json"),"local summary path")
            fields=src["fields"]
            require(type(fields) is dict and set(fields)<=set(progress.RESULT_FIELDS)
                    and {"role","at","cases"}<=set(fields),"summary fields")
            raw=audit.decode(small(root.joinpath(*parts)))
            row=dict(kind=src["kind"])
            for key,chain in fields.items():
                require(type(chain) is list and 1<=len(chain)<=5,"bounded keys")
                v=raw
                for k in chain:
                    require(type(v) is dict and type(k) is str and 1<=len(k)<=80,"object key")
                    v=v[k]
                row[key]=v
            progress.output_summary(row,role)
            require(0<native.ms(row["at"])<=int(time.time()*1000),"result timestamp")
            result.append(row)
        except BAD:
            continue
    return result


def existing_choices(folder,role,profile,match):
    """Read just one approved, existing local handover; no default file or directory scan."""
    name=profile.get("decision_source")
    if name is None:
        return None
    try:
        require(folder.name==role==profile["role"] and set(profile["scope"]["roots"])=={role}
                and role in native.LANES and type(name) is str
                and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}\.json",name)
                and not re.fullmatch(r"(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])\.json",name.lower())
                and name.lower() not in {"local.json","handover.json","delivery.json","preview.json",
                                         "preferences.json","ideas.json","target.json"},"decision scope")
        body=audit.decode(small(folder/name))
        require(body.get("role",role)==role,"role scope")
        if "ticket" in body:
            require(body["ticket"]["role"]==role and "ledger" in profile,"ticket scope")
            match["digest"]=audit.fingerprint(body)
        else:
            require(body["role"]==role,"summary scope")
        bundled=profile.get("share_outcomes") is True
        if bundled and "decisions" not in body and ("results" in body or "failures" in body):
            rows=[]
        else:
            rows=body["decisions"]
        require(type(rows) is list and len(rows)<=32,"decision source")
        skipped=[]
        safe=progress.decisions(rows,role,skipped=skipped)
        # A malformed source cannot certify that there were no decisions.
        if rows and not safe and not bundled:
            return None
        choices=dict(role=role,origin="receipt" if "ticket" in body else "summary",rows=safe,partial=bool(skipped))
        if bundled:
            for key,limit in (("results",3),("failures",8)):
                if key not in body:
                    continue
                items=body[key]
                if type(items) is not list or len(items)>limit:
                    choices[key+"_invalid"]=True
                    continue
                if key=="failures":
                    choices[key]=items
                    continue
                choices[key]=[]
                for row in items:
                    try:
                        progress.output_summary(row,role)
                        require(0<native.ms(row["at"])<=int(time.time()*1000),"result timestamp")
                        choices[key].append(row)
                    except BAD:
                        choices["results_invalid"]=True
            if "decisions" not in body or (rows and not safe):
                choices["rows"]=None
        if role=="review" and profile.get("share_wait") is True and "wait" in body:
            choices["wait"]=progress.wait_note(body["wait"])
        return choices
    except BAD:
        return None


# Selected source and release files. This path is separate from ordinary telemetry.
# There is no checkout, index update, history transfer or implicit workspace scan.
PUBLIC_REPO="ingijy/agent-event-lab"
PUBLIC_ID="1510539168"


def selection_name(name):
    require(type(name) is str and 0<len(name)<=230,"file name")
    parts=name.split("/")
    require(len(parts)<=16 and all(re.fullmatch(r"[\w-][\w. +()-]*",p)
            and p.rstrip(". ")==p and not Path(p).is_reserved()
            and not re.search(r"(?i)(^|[._ -])(env|secrets?|private|passwords?|creds?|credentials?|cookies?|"
                              r"blind|holdout|hidden|tokens?|chatlog|transcript|sessions?|logs?|"
                              r"__pycache__|node_modules|venv|id_rsa|id_ed25519|盲题|保留题|凭据|私钥)([._ -]|$)",p)
            for p in parts),"restricted path")
    require(parts[-1].lower() not in ("local.json","target.json","handover.json","selection.json",
             "delivery.json","preferences.json","mission.json","ideas.json","preview.json","auth.json",
             "source-receipt.json"),"control file")
    require(Path(name).suffix.lower() not in (".pem",".key",".pfx",".der",".p12",".sqlite",".db",
            ".sqlite3",".log",".exe",".dll",".bin",".pyc",".jsonl",".7z",".rar",".tar",".gz"),"unsupported type")
    return name


def inspect_selected(name,raw,*,depth=0,budget=None):
    selection_name(name)
    suffix=Path(name).suffix.lower()
    if suffix in (".zip",".whl"):
        require(depth==0 or (depth==1 and suffix==".whl"),"nested archive")
        if budget is None:
            budget=[64*1024*1024]
        for child,body in progress.members(raw,budget).items():
            inspect_selected(child,body,depth=depth+1,budget=budget)
    elif suffix not in (".png",".jpg",".jpeg",".webp",".mp4",".pdf",".gif"):
        text=raw.decode("utf-8")
        require("\x00" not in text and not re.search(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:gh[pousr]_|github_pat_|sk-)[A-Za-z0-9_-]{20,}|"
            r"(?i:authorization:\s*bearer\s+\S+|(?:api[_-]?key|password|access[_-]?token)\s*[:=]\s*['\"][^'\"]{8,}|"
            r"[a-z]:[\\/]Users[\\/]|/(?:Users|home)/[^/]+/)",text),"sensitive text")


def selected_files(folder,selection):
    files=selection["files"]
    require(type(files) is dict and 0<len(files)<=2000 and len({n.casefold() for n in files})==len(files),
            "source inventory")
    result={}
    remaining=24*1024*1024
    for name,expected in files.items():
        p=folder/"selected"/selection_name(name)
        require(p.is_file() and p.resolve(strict=True)==p and p.stat().st_nlink==1
                and p.stat().st_size<=remaining,"source file")
        with p.open("rb") as stream:
            raw=stream.read(remaining+1)
        remaining-=len(raw)
        require(remaining>=0 and digest(raw)==expected,"changed selection")
        inspect_selected(name,raw)
        result[name]=raw
    return result


class SourceRemote:
    """A role's pinned private archive or the one public product repository."""
    def __init__(self,target,active,deadline,public=False):
        self.active,self.deadline,self.public=active,deadline,public
        if public:
            self.repo,self.ident=PUBLIC_REPO,PUBLIC_ID
        else:
            cfg=progress.Client(target)
            self.repo,self.ident=cfg.repo,cfg.identifier
            require(self.repo.startswith("ingijy/") and self.repo!=PUBLIC_REPO,"archive scope")

    def request(self,path="",body=None,method="GET"):
        import subprocess
        self.active()
        allowed=min(8,self.deadline-time.monotonic())
        require(allowed>0,"time budget")
        args=["gh","api","--hostname","github.com","repos/"+self.repo+path,"--method",method]
        data=None
        if body is not None:
            args.extend(["--input","-"])
            data=audit.canonical(body).encode()
        proc=subprocess.run(args,input=data,timeout=allowed,capture_output=True,
                env=dict(os.environ,GH_PROMPT_DISABLED="1",GH_NO_UPDATE_NOTIFIER="1"))
        if (proc.returncode and method=="GET" and path.startswith("/git/ref/heads/")
                and b"(HTTP 404)" in proc.stderr):
            return None
        require(proc.returncode==0 and len(proc.stdout)<=4*1024*1024,"transfer")
        return audit.decode(proc.stdout)

    def target(self):
        d=self.request()
        require(d["full_name"]==self.repo and str(d["id"])==self.ident and not d["fork"] and not d["archived"]
                and d["private"] is (not self.public)
                and d["visibility"]==("public" if self.public else "private"),"visibility")

    def tip(self,branch):
        r=self.request("/git/ref/heads/"+branch)
        if r is None:
            require(not self.public,"missing product branch")
            return None
        require(r["ref"]=="refs/heads/"+branch and r["object"]["type"]=="commit" and
                audit.version(r["object"]["sha"]),"head")
        return r["object"]["sha"]

    def post(self,kind,body):
        s=self.request("/git/"+kind,body,"POST")["sha"]
        require(audit.version(s),"git identity")
        return s

    def entry(self,commit,path):
        if not commit:
            return None
        rev=commit
        for part in path.split("/"):
            tree=self.request("/git/trees/"+rev)
            require(not tree["truncated"],"partial directory")
            if not self.public:
                require(len(tree["tree"])==1,"unexpected archive branch")
            row=next((e for e in tree["tree"] if e["path"]==part),None)
            if row is None:
                require(self.public,"unexpected archive layout")
                return None
            require(row["type"]=="tree" and audit.version(row["sha"]),"folder")
            rev=row["sha"]
        return rev

    def matches(self,tree,expected):
        got=self.request("/git/trees/"+tree+"?recursive=1")
        require(got["sha"]==tree and not got["truncated"],"incomplete snapshot")
        return {e["path"]:(e["mode"],e["sha"]) for e in got["tree"] if e["type"]!="tree"}==expected

    def put(self,role,files,version=None,*,previous=None):
        import base64
        branch,path=("main","deliverables/"+version) if self.public else ("source/"+role,"files")
        self.target()
        old=self.tip(branch)
        existing=self.entry(old,path)
        expected={k:("100644",hashlib.sha1(b"blob "+str(len(v)).encode()+b"\0"+v).hexdigest())
                  for k,v in files.items()}
        if existing and self.matches(existing,expected):
            self.target()
            require(self.tip(branch)==old,"moved")
            return old
        require(not self.public or not existing,"different release already published")
        if not self.public:
            require(old==previous,"archive moved outside this writer")
        # Create objects only after identity, scope, collision and local byte checks.
        self.target()
        entries=[]
        for k,v in files.items():
            item=dict(path=k,type="blob",mode="100644")
            try:
                item["content"]=v.decode("utf-8")
            except UnicodeDecodeError:
                item["sha"]=self.post("blobs",dict(content=base64.b64encode(v).decode(),encoding="base64"))
                require(item["sha"]==expected[k][1],"changed binary")
            entries.append(item)
        child=self.post("trees",dict(tree=entries))
        require(self.matches(child,expected),"different bytes")
        body=dict(tree=[dict(type="tree",path=path,mode="040000",sha=child)])
        if old:
            base=self.request("/git/commits/"+old)["tree"]["sha"]
            require(audit.version(base),"base tree")
            body["base_tree"]=base
        tree=self.post("trees",body)
        title="Publish selected deliverables "+version if self.public else "Save selected "+role+" source"
        author=dict(name="Anatole Zhou",email="244210019+ingijy@users.noreply.github.com")
        new=self.post("commits",dict(message=title+" (automated) [skip ci]",tree=tree,
                       parents=[old] if old else [],author=author,committer=author))
        require(self.entry(new,path)==child,"wrong candidate")
        self.target()
        if old:
            self.request("/git/refs/heads/"+branch,dict(sha=new,force=False),"PATCH")
        else:
            self.request("/git/refs",dict(ref="refs/heads/"+branch,sha=new),"POST")
        require(self.tip(branch)==new and self.entry(new,path)==child and self.matches(child,expected),
                "readback")
        return new


def transfer_selection(folder,role,profile,package,identity,before_install):
    """Only a trusted local selection can opt in. No request for normal unselected stages."""
    target=profile.get("source_archive")
    path=folder/"selection.json"
    if not target or not path.is_file():
        return None
    result=dict(private="held",public="off")
    try:
        require(folder.name==profile["role"]==role and set(profile["scope"]["roots"])=={role}
                and role in native.LANES,"role")
        raw=small(path,512*1024)
        chosen=audit.decode(raw)
        if chosen.get("keep") is not True:
            return None
        require(chosen["role"]==role and type(chosen["schema"]) is int and chosen["schema"]==1 and
                set(chosen)<={"role","schema","keep","files","release"},"selection")
        def active():
            require(not (folder.parent/"STOP").exists() and not (folder.parent/("STOP-"+role)).exists()
                    and small(path,512*1024)==raw,"selection revoked or paused")
        active()
        state=folder/"source-receipt.json"
        prior=audit.decode(small(state)) if state.exists() else {}
        known_private=prior.get("last_private")
        now=time.time()
        selection=audit.fingerprint([role,target,chosen])
        if prior.get("done") is True and prior.get("selection")==selection:
            return progress.source_receipt(prior["result"])
        key=audit.fingerprint([selection,profile.get("publish_results") is True,
                               identity.get("archive") if "release" in chosen else None,
                               bool(before_install) if "release" in chosen else None,
                               bool(package and package["delivered"]) if "release" in chosen else None])
        if prior.get("key")==key:
            if prior.get("done") is True or 0<=now-prior["at"]<900:
                return progress.source_receipt(prior["result"])
        files=selected_files(folder,chosen)
        deadline=time.monotonic()+22
        active()
        result["content"]=audit.fingerprint(chosen["files"])
        result["files"]=len(files)
        remote=SourceRemote(target,active,deadline)
        rev=remote.put(role,files,previous=prior.get("last_private"))
        known_private=rev
        result.update(private="verified",commit=rev)
        release=chosen.get("release")
        if release is not None:
            result["public"]="held"
            require(role=="engine" and profile.get("publish_results") is True and
                    set(release)=={"approved","version","archive","files"} and release["approved"] is True
                    and package and package["result"]=="checks_passed" and package["direct_links"]==2
                    and package["delivered"] and before_install is True and identity.get("preflight")=="passed"
                    and re.fullmatch(HEX,release["archive"]) and release["archive"]==identity["archive"]
                    and package["archive"]==release["archive"][:16] and package["version"]==release["version"]
                    and re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}\.dev\d{1,5}",release["version"]),"release gate")
            approved=release["files"]
            require(type(approved) is dict and approved and all(chosen["files"][k]==v for k,v in approved.items()),
                    "release subset")
            deliver={k:files[k] for k in approved}
            publication=SourceRemote(None,active,deadline,public=True).put(role,deliver,release["version"])
            result.update(public="verified",published=publication)
        active()
        native.save(state,dict(key=key,selection=selection,done=True,at=now,result=result,last_private=known_private))
    except Exception:
        # Never interrupt the normal delivery, never retry in a loop or log a path/error body.
        if "key" in locals():
            try:
                active()
                native.save(state,dict(key=key,done=False,at=now,result=result,last_private=known_private))
            except Exception:
                pass
    return result


def report(folder,view,role,release,profile,notice,work=None,comparison=None,*,stage=False,cycle=None):
    identity={}
    if comparison is None:
        comparison={}
    package=product(folder,role,profile,identity)
    facts=evidence(folder,role,profile,package,identity,comparison)
    pending=[]
    match={}
    choices=existing_choices(folder,role,profile,match)
    failures=[]
    ledger=progress.read_tickets(Path(profile["ledger"]),role,pending,report_match=match,
                                 failure_rows=failures) if "ledger" in profile else None
    if "digest" in match and not match.get("confirmed"):
        choices=None
    prefs=folder/"preferences.json"
    preference=audit.decode(prefs.read_bytes()) if prefs.is_file() else None
    if preference and preference.get("release")!=release:
        preference=None
    summaries=existing_results(folder,role,profile)
    mapped=profile.get("work_sources")
    detail=choices or {}
    missing=bool(detail.get("results_invalid") or (mapped is not None and
                 (type(mapped) is not list or len(summaries or [])<len(mapped))))
    if "results" in detail:
        merged=list(summaries or [])
        known={audit.fingerprint(progress.output_summary(row,role)) for row in merged}
        for row in detail["results"]:
            key=audit.fingerprint(progress.output_summary(row,role))
            if key not in known:
                merged.append(row)
                known.add(key)
        missing |= len(merged)>3
        summaries=sorted(merged,key=lambda r:native.ms(r["at"]))[-3:]
    research=dict(role=role,failures=failures,missing=missing,
                  configured=profile.get("decision_source") is not None,
                  unbound="digest" in match and not match.get("confirmed"),
                  bundled=profile.get("share_outcomes") is True)
    kwargs=dict(product=package,ledger=ledger,program=notice,preference=preference,
                receipt=own_receipt(role,facts),summaries=summaries,research=research,
                choices=choices,
                capture=facts and facts["trial"],regression=facts and facts["regression"])
    kwargs["preflight"]=identity.get("preflight")
    if package:
        kwargs["before_install"]=progress.before_install(folder,identity,package,profile.get("preflight_links"))
    kwargs["references"]=("off" if (folder.parent/"NO-REFERENCES").exists() else
                          "check_stage" if profile.get("references_at_check") is True else "stage")
    if kwargs["references"]!="off":
        kwargs["reference_sync"]=reference_sync(folder,role)
    if role=="engine":
        last=previous_cycle(folder)
        if last:
            kwargs["version_sync"]=last
        if stage and cycle is not None and package and package.get("sealed") and audit.version(package.get("rule")):
            cycle.update(version=package["version"],archive=identity.get("archive"))
    kwargs["benefit"]=comparison_source(folder,role,profile,view,package,identity,comparison,facts)
    if stage and profile.get("restore_receipt") is True:
        try:
            kwargs["restored"]=progress.restore_output(audit.decode(small(folder/"restore-last.json",512)),role)
        except BAD:
            pass
    if stage and os.environ.get("AEL51_STAGE"):
        try:
            kwargs["maintenance"]=progress.validated_maintenance(audit.decode(os.environ["AEL51_STAGE"]),release)
        except BAD:
            pass
    if stage and profile.get("source_archive"):
        kwargs["sources"]=transfer_selection(folder,role,profile,package,identity,kwargs.get("before_install"))
    data=progress.compact(view,role,release,**kwargs)
    if cycle:
        m=data["management"]
        seen=m.get("reference_sync",{}).get("seen")
        cycle["gap"]=seen if seen and not any(r["n"]==seen for r in m.get("reference_output",[])) else None
    # Only a local reconstruction aid. Nothing in this file authorizes work.
    local=dict(role=role,observer=release,ledger=ledger,pending=pending if ledger else None,
               current_package=package,last_turn=view["lanes"][role]["agents"][0]["turns"][-1:] or None,
               status="hold",recheck=["authority","pause","budget","goal","candidate","criteria","inflight",
               "sequence","pending_vs_artifacts","pinned_rules","prior_receipts"])
    local["local_returns"] = view["lanes"][role].get("local_returns")
    local["read_order"] = ["version_and_changes","selected_fields","exceptions","visual_if_needed"]
    if facts:
        facts["interval"]=interval(folder,data,comparison)
        local["evidence"]=facts
        local["work"]=advice(role,facts)
        if work is not None:
            work.update(local["work"])
    native.save(folder/"handover.json",local)
    return data,kwargs


def execute(root,action,role,notice,fallback):
    audit.require(role in native.LANES and action in ("check","preview","stage"),"action")
    folder=root/role
    audit.require(folder.is_dir() and folder.resolve()==folder and not (root/"STOP").exists() and
                  not (root/("STOP-"+role)).exists(),"stopped")
    # Lock BEFORE any local role read, including the ticket and package snapshot.
    with closing(sqlite3.connect(folder/"writer.sqlite3",timeout=.1)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        return observe(root,folder,action,role,notice,fallback)


def observe(root,folder,action,role,notice,fallback):
    audit.require(not (root/"STOP").exists() and not (root/("STOP-"+role)).exists(),"stopped")
    profile=audit.decode((folder/"local.json").read_bytes())
    audit.require(profile["role"]==role and set(profile["scope"]["roots"])=={role},"role")
    release=HERE.name
    if action=="check":
        prefs=folder/"preferences.json"
        try:
            item=policy.Reader(folder/"rules",role).inspect()
        except policy.ERRORS:
            previous=audit.decode(prefs.read_bytes()) if prefs.is_file() else {}
            last=previous.get("ready") if previous.get("role")==role else None
            item=dict(role=role,status="keep_previous",program_status="local_error",
                      ready=last if audit.version(last) else None)
            native.save(prefs,dict(release=release,**item))
            print(json.dumps(dict(role=role,status="local_error",collector=release)))
            return 2
        saved=dict(release=release,**item)
        work=None
        if not fallback and item["status"] in ("cached","unchanged","ready_next_task") and (root/"mission.json").is_file():
            identity={}
            try:
                package=product(folder,role,profile,identity)
            except BAD:
                package,identity=None,{}
            work=advice(role,evidence(folder,role,profile,package,identity))
            if work:
                key=audit.fingerprint([role,release,item["ready"],identity.get("archive"),work])
                if item["status"] in ("cached","unchanged") and prefs.is_file():
                    try:
                        previous=audit.decode(small(prefs))
                        if previous.get("brief_key")==key:
                            work=shorter(work,role)
                    except BAD:
                        pass
                saved["brief_key"]=key
        native.save(prefs,saved)
        extra=None
        if (not fallback and profile.get("references_at_check") is True
                and item.get("scope")=="preferences_only" and audit.version(item.get("base"))
                and item["status"] in ("cached","unchanged","ready_next_task")):
            audit.sync_pin(item,role,"live")
            extra=optional_reference(root,folder,role,None,None)
            if role=="engine" and not extra:
                extra=opening_excerpt(root,folder)
        out=dict(item,collector=release)
        if not fallback and item.get("routine") in policy.FOCUS and item.get("status") in ("ready_next_task","cached","unchanged"):
            out["focus"]=policy.FOCUS[item["routine"]]
        finish_output(folder,out,work,extra)
        return int(item["status"]=="keep_previous")
    if fallback and action=="stage":
        raise ValueError("fallback is read only")
    status={"current":"unchanged","review_required":"review_required","invalid":"keep_previous",
            "incompatible":"keep_previous","unavailable":"keep_previous"}.get(notice,"unknown")
    view=update(folder,role,profile["scope"])
    work,comparison,cycle={},{},{}
    data,kwargs=report(folder,view,role,release,profile,status,work,comparison,stage=action=="stage",cycle=cycle)
    if action=="preview":
        native.save(folder/"preview.json",data)
        emit(dict(status="local_only",release=release,role=role,calls=data["development"]["calls"]),work)
        return 0
    return deliver(root,folder,role,view,release,data,kwargs,status,work,comparison,cycle=cycle)


def reference_doc(doc, role):
    require(type(doc) is dict and set(doc)=={"schema","role","high","items"}
            and type(doc["schema"]) is int and doc["schema"]==1 and doc["role"]==role
            and type(doc["high"]) is int and 0<=doc["high"]<=999999999, "reference envelope")
    rows=native.idea_rows(doc["items"],full=True)
    require(not rows or rows[-1]["n"]<=doc["high"],"reference sequence")
    return doc


def reference_sync(folder,role):
    """Local cursor and flush evidence are distinct from observed root command output."""
    try:
        path=folder/"ideas-check.json"
        if not path.exists():
            return dict(state="absent",seen=0,loaded=0,flushed=[])
        stamp=audit.decode(small(path,1024))
        require(stamp["role"]==role and folder.name==role,"scope")
        local=folder/"ideas.json"
        doc=reference_doc(audit.decode(small(local,20480)),role) if local.exists() else None
        high=doc["high"] if doc else 0
        seen=stamp["seen"]
        require(type(seen) is int and 0<=seen<=high,"cursor")
        ids=stamp.get("flushed",[])
        require(type(ids) is list and len(ids)<=4 and all(
            type(n) is int and 0<n<=seen for n in ids) and ids==sorted(set(ids)),"ids")
        return dict(state=progress.option(stamp.get("state","legacy"),
                    ("legacy","pending","current","timeout","failed")),
                    loaded=high,seen=seen,flushed=ids)
    except BAD:
        return dict(state="invalid",seen=0,loaded=0,flushed=[])


def optional_reference(root, folder, role, client, result, *, probe=None):
    """Optional display. The two natural boundaries share one throttle and cursor."""
    pending=None
    try:
        def active():
            return not any((root/key).exists() for key in ("STOP","STOP-"+role,"NO-REFERENCES"))
        opening=client is None and result is None
        if role not in native.LANES or folder!=root/role or not active():
            return None
        if probe is not None:
            require(role=="engine" and client and audit.version(probe["private"]),"version pin")
        elif not opening and (client is None or result.get("status")!="verified"
                              or not audit.version(result.get("commit"))):
            return None
        now=int(time.time())
        clock=folder/"ideas-check.json"
        local=folder/"ideas.json"
        require(folder.resolve()==folder and not clock.is_symlink() and not local.is_symlink(),"local only")
        seen=0
        stamp={}
        if clock.exists():
            stamp=audit.decode(small(clock,1024))
            require(stamp["role"]==role and type(stamp["at"]) is int and type(stamp["seen"]) is int
                    and 0<=stamp["seen"]<=999999999,"reference cache")
            if probe is None and 0<=now-stamp["at"]<900:
                return None
            seen=stamp["seen"]
        previous=reference_doc(audit.decode(small(local,20480)),role) if local.exists() else None
        ids=stamp.get("flushed",[])
        if not (type(ids) is list and len(ids)<=4 and all(
                type(n) is int and 0<n<=seen for n in ids) and ids==sorted(set(ids))):
            ids=[]
        pending=dict(role=role,at=now,seen=seen,state="pending",flushed=ids)
        opened=stamp.get("opened",0)
        if type(opened) is int and 0<opened<=seen:
            pending["opened"]=opened
        native.save(clock,pending)
        if probe is not None:
            commit=probe["private"]
        elif opening:
            client=progress.Client(audit.decode(small(root/"target.json",2048)))
            client.private(brief=True)
            require(active(),"stopped")
            tip=client.call(client.prefix+"/git/ref/heads/"+progress.BRANCH,timeout=2)
            require(tip["ref"]=="refs/heads/"+progress.BRANCH and tip["object"]["type"]=="commit","wrong stream")
            commit=tip["object"]["sha"]
        else:
            commit=result["commit"]
        require(active() and audit.version(commit),"stopped or unpinned")
        doc=reference_doc(client.ideas(role,commit),role)
        require(active() and doc["high"]>=seen,"older or stopped")
        if previous:
            require(doc["high"]>=previous["high"] and all(
                r["n"]>previous["high"] or r in previous["items"] for r in doc["items"]),
                "rewritten or restored reference")
        new=[dict(n=r["n"],summary=r["summary"]) for r in doc["items"] if r["n"]>seen]
        native.save(local,doc)
        if not active():
            return None
        if probe is not None:
            probe.update(ideas="checked",high=doc["high"])
        if not new:
            native.save(clock,dict(pending,state="current"))
            return None
        flushed=(ids+[row["n"] for row in new])[-4:]
        if opening and role=="engine":
            pending["opened"]=doc["high"]
        return dict(label=native.idea_label(role),items=new),dict(
            pending,seen=doc["high"],state="current",flushed=flushed)
    except Exception as exc:
        if pending is not None:
            try:
                state="timeout" if isinstance(exc,(TimeoutError,subprocess.TimeoutExpired)) else "failed"
                native.save(clock,dict(pending,state=state))
            except BAD:
                pass
        # A missing file, malformed data or timeout cannot change a verified delivery.
        return None


# Only identifiers from the shared management index. No peer reports or document
# bodies. New research material for this role travels via the typed idea channel.
INDEX={"README.md":"入口","METHOD.md":"方法","RESEARCH.md":"研究","decisions.md":"取舍",
       "COMPARISON.md":"对照","activity":"交接","milestones":"里程碑"}


def previous_cycle(folder):
    try:
        row=audit.decode(small(folder/"version-sync.json",4096))
        progress.last_cycle(row)
        require(type(row["at"]) is int and type(row["index"]) is dict,"cycle")
        return row
    except BAD:
        return {}


def opening_excerpt(root,folder):
    """One short, distinct preview for a retained item missing root evidence.

    Never rewind the cursor or replay old summaries. The version probe must
    independently have fetched the same item after the original delivery.
    """
    try:
        last=previous_cycle(folder)
        n=last.get("gap")
        if (type(n) is not int or last["ideas"]!="checked" or last["high"]!=n or
                any((root/k).exists() for k in ("STOP","STOP-engine","NO-REFERENCES"))):
            return None
        state=reference_sync(folder,"engine")
        stamp=audit.decode(small(folder/"ideas-check.json",1024))
        if (state["state"]!="current" or state["seen"]!=n or state["loaded"]!=n
                or stamp.get("opened",0)>=n or not 0<=int(time.time())-stamp["at"]<900):
            return None
        item=reference_doc(audit.decode(small(folder/"ideas.json",20480)),"engine")["items"][-1]
        if item["n"]!=n or item["detail"]==item["summary"]:
            return None
        text=item["detail"]
        if len(text)>65:
            end=max(text.rfind(p,0,65) for p in "。？！")
            text=text[:end+1] if end>=25 else text[:64].rstrip()+"…"
        rows=native.idea_rows([dict(n=n,summary="正文节选 "+text)])
        ids=sorted(set(state["flushed"]+[n]))[-4:]
        return dict(label=native.idea_label("engine"),items=rows),dict(stamp,opened=n,flushed=ids)
    except BAD:
        return None


def checked_head(client,prefix,branch):
    ref=client.call(prefix+"/git/ref/heads/"+branch,timeout=2)
    require(ref["ref"]=="refs/heads/"+branch and ref["object"]["type"]=="commit"
            and audit.version(ref["object"]["sha"]),"unconfirmed tip")
    return ref["object"]["sha"]


def shared_index(client,commit):
    require(audit.version(commit),"unverified index")
    entries=client.call(client.prefix+"/contents/management?ref="+commit,timeout=2)
    require(type(entries) is list and 0<len(entries)<1000,"incomplete index")
    result={}
    for e in entries:
        k=e["name"]
        if k in INDEX:
            require(k not in result and e["path"]=="management/"+k and audit.version(e["sha"])
                    and e["type"]==("file" if k.endswith(".md") else "dir")
                    and not e.get("target") and not e.get("submodule_git_url"),"invalid index")
            result[k]=e["sha"]
    require({"README.md","METHOD.md"}<=result.keys(),"incomplete index")
    return result


def version_probe(root,folder,cycle,client,result,out):
    """One best-effort probe after a successful stage. No ticket or bootstrap writes."""
    def stopped():
        return (root/"STOP").exists() or (root/"STOP-engine").exists()
    old=previous_cycle(folder)
    now=int(time.time())
    off=(root/"NO-REFERENCES").exists()
    same=all(old.get(k)==cycle[k] for k in ("version","archive"))
    if same and (old.get("ideas")!="off" or off):
        if (old["rules"] and old["observer"] and old["documents"]=="checked" and old["ideas"]!="failed"
                or 0<=now-old["at"]<900):
            return None,None
    row=dict(cycle,role="engine",at=now,rules=None,observer=None,private=None,
             documents="failed",index=old.get("index",{}),ideas="off" if off else "failed")
    progress.last_cycle(row)
    delta=[]
    require(not stopped(),"stopped")
    try:
        reader=policy.Reader(folder/"rules","engine")
        reader.fetch_timeout=3
        item=reader.inspect(refresh=True,cache_failures=False)
        require(item["role"]=="engine" and item["status"] in ("unchanged","ready_next_task")
                and audit.version(item["observed"]) and item["routine"] in policy.FOCUS
                and all(item["options"][k] in values for k,values in policy.KEYS.items()),"policy")
        row["rules"]=item["observed"]
        if old.get("rules")!=row["rules"]:
            delta.append("协作有待审项" if item["program_status"]=="review_required" else "协作已核")
            delta.append("新任务偏好 "+"/".join(item["options"][k] for k in policy.KEYS))
            delta.append(policy.FOCUS[item["routine"]])
    except Exception:
        delta.append("协作待核")
    require(not stopped(),"stopped")
    if client is None:
        client=progress.Client(audit.decode(small(root/"target.json",2048)))
    try:
        row["observer"]=checked_head(client,"repos/ingijy/agent-event-lab","coordination-observer")
        if old.get("observer")!=row["observer"] and row["observer"]!=out["collector"]:
            delta.append("管理程序有差异，留待维护复核")
    except Exception:
        delta.append("管理版本待核")
    require(not stopped(),"stopped")
    try:
        if result.get("status")=="verified" and audit.version(result.get("commit")):
            row["private"]=result["commit"]
        else:
            client.private(brief=True)
            require(not stopped(),"stopped")
            row["private"]=checked_head(client,client.prefix,progress.BRANCH)
        require(not stopped(),"stopped")
        index=shared_index(client,row["private"])
        changes=[v for k,v in INDEX.items() if index.get(k)!=row["index"].get(k)]
        if changes and row["index"]:
            delta.append("管理索引变更 "+"、".join(changes))
        row.update(index=index,documents="checked")
    except Exception:
        delta.append("管理索引待核")
    extra=None
    if row["private"] and not off:
        extra=optional_reference(root,folder,"engine",client,result,probe=row)
    if row["ideas"]=="failed":
        delta.append("参考待核")
    if stopped():
        return None,None
    if delta:
        out["cloud"]=" · ".join(delta)
    if extra and out["status"] in ("cached","unchanged"):
        out["version_reference"]=True
    return extra,row


def finish_stage(root,folder,role,cycle,client,result,out,work):
    extra=row=None
    if role=="engine" and cycle and cycle.get("archive"):
        try:
            extra,row=version_probe(root,folder,cycle,client,result,out)
        except Exception:
            out["cloud"]="换版核对未完成"
    if row is None and client and result.get("status")=="verified":
        extra=optional_reference(root,folder,role,client,result)
    if (not row and role=="engine" and cycle and cycle.get("archive")
            and not any((root/key).exists() for key in ("STOP","STOP-engine","NO-REFERENCES"))):
        prior=previous_cycle(folder)
        if (prior.get("archive")==cycle["archive"] and prior.get("version")==cycle["version"]
                and prior.get("gap")!=cycle.get("gap")):
            row=dict(prior,gap=cycle.get("gap"))
    finish_output(folder,out,work,extra)
    if row:
        try:
            sys.stdout.flush()
            target=folder/"version-sync.json"
            if not target.is_symlink():
                native.save(target,row)
        except BAD:
            pass


def deliver(root,folder,role,view,release,data,kwargs,status,work=None,comparison=None,*,cycle=None):
    # Stable signature excludes collection/sending time. No model or regular timer.
    state=folder/"delivery.json"
    before=audit.decode(state.read_bytes()) if state.exists() else {}
    audit.require(not before or (before["role"]==role and before["status"] in ("verified","unchanged","pending")),
                  "wrong delivery record")
    signature=audit.fingerprint(data)
    # Carry a probe on the next real change. Do not create a new upload just to
    # describe our previous read. Remote comparison still uses the full hash.
    stable=signature
    if "last_version_sync" in data["management"]:
        m=dict(data["management"])
        m.pop("last_version_sync")
        stable=audit.fingerprint(dict(data,management=m))
    if (before.get("status") in ("verified","unchanged") and
            (before.get("data_hash")==signature or before.get("stable_hash",before.get("data_hash"))==stable)):
        out=dict(status="cached",role=role,collector=release)
        finish_stage(root,folder,role,cycle,None,out,out,shorter(work,role) if work else None)
        return 0
    client=progress.Client(audit.decode((root/"target.json").read_bytes()))
    if (before.get("status")=="pending" and before.get("data_hash")==signature
            and 0 <= int(time.time())-before["attempted"] < 900):
        print('{"status":"pending"}')
        return 1
    if before.get("status")=="pending":
        if before.get("document_hash"):
            before=progress.recover(client,role,before) or {}
            if before:
                native.save(state,before)
        elif "confirmed" in before:
            before=before["confirmed"] or {}
        else:
            raise ValueError("review old pending record without an intent")
        if before.get("data_hash")==signature:
            out=dict(status=before["status"],role=role,collector=release)
            finish_stage(root,folder,role,cycle,client,out,out,work)
            return 0
    prior=before.get("data_hash")
    baseline=baseline_for(data,comparison)
    record=dict(attempted=int(time.time()),role=role,data_hash=signature,status="pending",previous_hash=prior,baseline=baseline,
                confirmed=before or None)
    def checkpoint(**fields):
        record.update(fields)
        native.save(state,record)
        audit.require(not (root/"STOP").exists() and not (root/("STOP-"+role)).exists(),"stopped")
    native.save(state,record)
    audit.require(not (root/"STOP").exists() and not (root/("STOP-"+role)).exists(),"stopped")
    result=progress.publish(client,view,role,release,previous_hash=prior,previous_blob=before.get("blob"),
                            checkpoint=checkpoint,**kwargs)
    # Fixed-size latest receipt. Never nest a history of prior attempts.
    native.save(state,dict(role=role,data_hash=signature,stable_hash=stable,previous_hash=prior,attempted=record["attempted"],baseline=baseline,
                           reads=client.reads,writes=client.writes,**result))
    out=dict(status=result["status"],program=status,role=role,collector=release)
    m=data["management"]
    w=m.get("behavior") or {}
    if w.get("three_errors") or w.get("identical_after_first"):
        out["review_hint"]="核对连续失败或重复大输出是否仍有必要，保留必要验证。"
    finish_stage(root,folder,role,cycle,client,result,out,work)
    return 0


def finish_output(folder,out,work,extra):
    if extra:
        out["optional_reference"]=extra[0]
    emit(out,work)
    if extra:
        try:
            sys.stdout.flush()
            native.save(folder/"ideas-check.json",extra[1])
        except BAD:
            pass


if __name__=="__main__":
    try:
        root,action,role,notice,status=sys.argv[1:]
        sys.exit(execute(Path(root).resolve(strict=True),action,role,notice,status=="fallback"))
    except Exception:
        sys.exit("Observation skipped. Preserve the original delivery and any pause.")
