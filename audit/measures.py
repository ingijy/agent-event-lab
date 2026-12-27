"""Views over the local observation index. All clocks UTC. No external endpoints."""
import collections
import datetime
import json
import math
import sys
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from native import LANES, METRICS, stamp


def distribution(items):
    seq = sorted(items)
    def point(q):
        return seq[math.ceil(len(seq)*q)-1] if seq else None
    return dict(n=len(seq), p50=point(.5), p95=point(.95), maximum=point(1))


def sweep(intervals):
    changes = collections.Counter()
    for left, right in intervals:
        if left is not None and right is not None and right > left:
            changes[left] += 1
            changes[right] -= 1
    bins = collections.Counter()
    n = peak = 0
    t0 = tp = None
    for t, d in sorted(changes.items()):
        if t0 is not None and t > t0:
            bins[n] += t-t0
            if n > peak:
                peak, tp = n, t0
        n += d
        t0 = t
    return dict(peak=peak, peak_at=stamp(tp), union_ms=sum(v for k,v in bins.items() if k),
                sum_ms=sum(k*v for k,v in bins.items()), by_active_ms=dict(sorted(bins.items())))


def tokens(rows):
    return dict(calls=len(rows), **{k:sum(row[i+4] for row in rows) if rows else None for i,k in enumerate(METRICS)})


def groups(rows, key):
    bins = collections.defaultdict(list)
    for row in rows:
        bins[key(row)].append(row)
    return {k:tokens(v) for k,v in sorted(bins.items())}


def hints(commands):
    """Commands are equality observations only. Matched output sizes do not prove equal inputs."""
    index = collections.defaultdict(list)
    same_output = observed = 0
    for ts, who, record in sorted(commands):
        sig, category, size, rc = record[:4]
        index[sig].append((ts,who,category,size,rc,record[4] if len(record)>4 else None))
    failed = large = across = 0
    leads = []
    for group in index.values():
        hashes = [x[5] for x in group if x[5]]
        observed += len(hashes)
        same_output += len(hashes)-len(set(hashes))
        reason = []
        if len({x[1] for x in group}) > 1:
            across += 1
            reason.append("multi_actor")
        if sum(x[2]=="read" and x[3] >= 8000 for x in group) >= 2:
            large += 1
            reason.append("large_repeat")
        if any(group[i][4] not in (0,None) and group[i][4] == group[i-1][4] == group[i-2][4] for i in range(2,len(group))):
            failed += 1
            reason.append("same_exit")
        if reason:
            leads.append(dict(kind=reason, actors=sorted({x[1] for x in group}), n=len(group), first=stamp(group[0][0]),
                              last=stamp(group[-1][0]), nonzero=sum(x[4] not in (0,None) for x in group)))
    return dict(three_errors=failed, large_repeats=large, multi_actor=across, large_fingerprints=observed,
                identical_after_first=same_output if observed else None, sample=sorted(leads,key=lambda x:-x["n"])[:12])


def summarize(db, nodes, since):
    rows = list(db.execute("SELECT tid,lane,parent,category,created,meta FROM files ORDER BY created,tid"))
    alias = {}
    lane_counts = collections.Counter()
    for tid,lane,parent,cat,created,m in rows:
        if parent:
            lane_counts[lane] += 1
        alias[tid] = lane[0].upper()+(str(lane_counts[lane]).zfill(3) if parent else "000")
    views = {}
    all_windows = []
    for side in LANES:
        results = []
        worker_windows, lane_windows, samples, lag, issued, commands = [],[],[],[],{},[]
        buckets = collections.defaultdict(list)
        errors = collections.Counter()
        meter = collections.Counter()
        scope = []
        lead = next((x[0] for x in rows if x[1]==side and not x[2]),None)
        if not lead:
            continue
        checks = []
        policy_outputs = []
        used = []
        delivery = collections.defaultdict(list)
        parent_activity = {}
        start_info = {}
        for who, what, t, value in db.execute("""SELECT marks.tid,kind,ts,value FROM marks JOIN files USING(tid)
            WHERE lane=? AND kind IN ('child_started','child_completed') ORDER BY ts""",(side,)):
            child, model, level = json.loads(value)
            if child not in alias:
                errors["unlinked_activity"] += 1
                continue
            if what == "child_started":
                start_info[child] = [model,level]
                parent_activity[child] = who
            else:
                delivery[child].append(t)
        tool_stats = collections.Counter()
        footprint = {key:collections.Counter() for key in ("lead","children")}
        starts = []
        config = collections.Counter()
        for tid,lane,parent,cat,created,encoded in rows:
            if side != lane:
                continue
            m = json.loads(encoded)
            obs = m.get("returns_v1")
            if obs:
                starts.append(obs["first"])
                for k in ("frames","images","with_images","text_chars","large_text","truncated","text_unknown"):
                    footprint["children" if parent else "lead"][k] += obs[k]
            for k in ("foreign","bad_usage","dup_usage","counter_gaps","inherited","unparsed"):
                errors[k] += m[k]
            if tid not in nodes:
                errors["missing_metadata"] += 1
            who = alias[tid]
            calls = list(db.execute("SELECT ts,turn,model,effort,input,cached,output,reasoning,total FROM usage WHERE tid=? ORDER BY ts",(tid,)))
            samples.extend(calls)
            buckets[cat].extend(calls)
            turns, statuses = [], {}
            for key, start, end, state, why in db.execute("SELECT turn,start,end,result,reason FROM turns WHERE tid=? ORDER BY start",(tid,)):
                statuses[key] = state
                if end is not None and end >= start:
                    lane_windows.append((start,end))
                    all_windows.append((start,end))
                    if parent:
                        worker_windows.append((start,end))
                turns.append(dict(start=stamp(start),end=stamp(end),status=state,reason=why,
                                  usage=tokens([c for c in calls if c[1]==key])))
            for c in calls:
                scope.append((statuses.get(c[1],"unknown"),c))
            pending = [t["end"] for t in turns if t["status"]=="completed"]
            local_lag = []
            closed = [end for end, in db.execute("SELECT end FROM turns WHERE tid=? AND result='completed' ORDER BY end",(tid,))]
            if parent and parent_activity.get(tid) != parent:
                errors["unconfirmed_parent"] += 1
            if parent and len(closed) == len(delivery[tid]):
                for a,b in zip(closed, delivery[tid]):
                    if 0 <= b-a <= 60000:
                        local_lag.append(b-a)
                lag.extend(local_lag)
            if parent:
                errors["unmatched_receipt"] += abs(len(pending)-len(local_lag))
            acts = list(db.execute("SELECT kind,ts,done,state,aux FROM actions WHERE tid=? ORDER BY ts",(tid,)))
            action_types = collections.Counter(a[0] for a in acts)
            waits = [(a,b) for k,a,b,_,_ in acts if k in ("wait","wait_agent","sleep") and b]
            tool_stats.update(action_types)
            if not parent:
                for kind in ("spawn_agent","followup_task"):
                    req = [a for a in acts if a[0]==kind]
                    after = [a for a in req if a[1]>=since]
                    issued[kind] = dict(requests=len(req),states=dict(collections.Counter(a[3] or "unknown" for a in req)),
                                        since_requests=len(after),since_states=dict(collections.Counter(a[3] or "unknown" for a in after)))
                for a in acts:
                    if a[0] == "spawn_agent" and a[3] == "created":
                        _, mo, ef, no_history = json.loads(a[4])
                        config["explicit_model"] += mo
                        config["explicit_effort"] += ef
                        config["without_history"] += no_history
            marks = list(db.execute("SELECT kind,ts,amount,value FROM marks WHERE tid=? ORDER BY ts",(tid,)))
            mm = collections.Counter()
            hist = []
            for kind,t,amount,v in marks:
                mm[kind] += 1
                if kind in ("ready","sync_failure"):
                    checks.append(dict(at=stamp(t),kind=kind,value=v))
                elif kind == "coordination_review":
                    policy_outputs.append(dict(at=stamp(t),value=v))
                elif not parent and kind in ("observer_check","observer_stage","brief_check","brief_stage"):
                    collector,pin=json.loads(v)
                    used.append(dict(at=stamp(t),kind=kind,collector=collector,pin=pin))
                elif kind == "command":
                    data=json.loads(v)
                    commands.append((t,who,data))
                    mm["exit_nonzero"] += int(data[3] not in (None,0))
                    mm["sync_sized_reads"] += int(data[1]=="read" and data[2]>=8000)
                elif kind == "compacted":
                    hist.append(stamp(t))
                elif kind == "near_compaction":
                    mm["compaction_tokens"] += amount
                elif kind == "compact_span":
                    mm["compaction_ms"] += amount
            count = tokens(calls)
            snapshot = m.get("snapshot")
            expected = nodes.get(tid,[None])[-1]
            meter["snapshot_sum"] += snapshot or 0
            meter["thread_counter_sum"] += expected or 0
            meter["snapshot_missing"] += int(snapshot is None)
            meter["snapshot_equals_db"] += int(snapshot is not None and snapshot==expected)
            meter["reconciled"] += int(snapshot is not None and snapshot+mm["compaction_tokens"] == count["total"])
            meter["with_usage"] += bool(calls)
            meter["thread_match"] += int(bool(calls) and count["total"]==m.get("previous"))
            meter["no_detail"] += int(not calls)
            meter["compactions"] += len(hist)
            meter["near_compaction"] += mm["near_compaction"]
            meter["linked_tokens"] += mm["compaction_tokens"]
            meter["compaction_ms"] += mm["compaction_ms"]
            meter["with_reasoning_count"] += int(bool(count["reasoning"]))
            results.append(dict(id=who,parent=alias.get(parent),category_hint=cat,created=stamp(created),turns=turns,
                usage=count, models=groups(calls, lambda c:c[2]), effort=groups(calls,lambda c:c[3]),spawn_label=start_info.get(tid),
                tool_requests=len(acts),actions=dict(action_types),wait=sweep(waits),commands=mm["command"],
                nonzero=mm["exit_nonzero"],file_changes=mm["file_change"],compactions=hist,compact_ms=mm["compaction_ms"],
                associated_tokens=mm["compaction_tokens"],completed_receipts=len(delivery[tid]),receipt_ms=distribution(local_lag),
                snapshot=snapshot,reconciled=(snapshot is not None and snapshot+mm["compaction_tokens"] == count["total"]),
                adoption=None,integration=None))
        by_status = {}
        for st in ("completed","failed","aborted","open","unknown"):
            by_status[st] = tokens([c for s,c in scope if s == st])
        spans = [(max(a,since),b) for a,b in lane_windows if b>since]
        views[side] = dict(threads=len(results),children=sum(1 for x in results if x["parent"]),agents=results,
                           all=tokens(samples),since=tokens([x for x in samples if x[0]>=since]),
                           first=stamp(min((x[0] for x in samples),default=None)),last=stamp(max((x[0] for x in samples),default=None)),
                           models=groups(samples,lambda c:c[2]),efforts=groups(samples,lambda c:c[3]),
                           categories={key:tokens(v) for key,v in buckets.items()},checks=checks,coordination_outputs=policy_outputs,
                           observed_boundaries=used,
                           hourly=groups(samples, lambda c:stamp(c[0])[:13]),by_turn_result=by_status,dispatch=issued,
                           child_config=dict(config),spawn_efforts=dict(collections.Counter(v[1] for v in start_info.values())),
                           local_returns=dict(first=stamp(min(starts)),**footprint) if starts else None,
                           quality=dict(errors),tools=dict(tool_stats),meter=dict(meter),receipt_ms=distribution(lag),
                           finished_windows=sweep(lane_windows),worker_windows=sweep(worker_windows),after=sweep(spans),hints=hints(commands))
    return dict(schema=1,since=stamp(since),lanes=views,combined=sweep(all_windows))
