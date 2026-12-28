"""Views over the local observation index. All clocks UTC. No external endpoints."""
import collections
import datetime
import json
import math
import sys
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from native import ms, LANES, METRICS, stamp, EDIT_GROUPS, EDIT_OPS, OPERATIONS
import audit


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


def response_anchor(db, lead, turn, at, pin, through):
    """An adjacent model response is a narrow observation, not the cost of the operation."""
    prev=db.execute("SELECT MAX(ts) FROM usage WHERE tid=? AND turn=? AND ts<?",(lead,turn,at)).fetchone()[0]
    row=db.execute("""SELECT ts,turn,model,effort,input,cached,output,reasoning,total FROM usage
        WHERE tid=? AND turn=? AND ts>? AND ts<=? ORDER BY ts LIMIT 1""",(lead,turn,at,through)).fetchone()
    if not (prev and row and 0<row[0]-at<=90000 and row[2]!="unknown" and row[3]!="unknown"):
        return None
    times=(lead,prev,row[0])
    actions=list(db.execute("SELECT kind,done FROM actions WHERE tid=? AND done>? AND done<=?",times))
    commands=list(db.execute("""SELECT kind,ts FROM marks WHERE tid=? AND ts>? AND ts<=? AND
        (kind IN ('command','compacted','compact_span','file_change') OR kind GLOB 'child_*')""",times))
    if (len(actions)!=1 or actions[0][0]!="exec" or abs(actions[0][1]-at)>300 or commands!=[("command",at)]
            or db.execute("SELECT COUNT(*) FROM usage WHERE tid=? AND ts>? AND ts<=?",times).fetchone()[0]!=1):
        return None
    return dict(condition=audit.fingerprint([pin,row[2],row[3]]),usage=tokens([row]))


def paired_reads(db,role,cutoff,after,through):
    """Compare one isolated response per unchanged command AND large result. No commands or keys leave."""
    if role!="engine" or not cutoff<after<through:
        return None
    lead,=db.execute("SELECT tid FROM files WHERE lane=? AND parent IS NULL",(role,)).fetchone()
    def events(low,high):
        rows=db.execute("""SELECT ts,value FROM marks WHERE tid=? AND kind='command' AND ts>? AND ts<=?
                           ORDER BY ts,id""",(lead,low,high))
        for t,v in rows:
            cmd=json.loads(v)
            if len(cmd)==5 and cmd[1]=="read" and cmd[2]>=8000 and cmd[3]==0 and cmd[4]:
                yield (cmd[0],cmd[2],cmd[4]),t
    fresh={}
    n=0
    for key,t in events(after,through):
        n+=1
        fresh.setdefault(key,t)
    earlier={}
    if fresh:
        for key,t in events(0,cutoff):
            if key in fresh:
                earlier[key]=t
    samples=[]
    def adjacent(key,t,limit):
        turn=db.execute("SELECT turn FROM usage WHERE tid=? AND ts<? ORDER BY ts DESC LIMIT 1",(lead,t)).fetchone()
        if turn:
            return response_anchor(db,lead,turn[0],t,key,limit)
    for key,old in earlier.items():
        a=adjacent(key,old,cutoff)
        c=adjacent(key,fresh[key],through)
        if a and c and a["condition"]==c["condition"]:
            samples.append((a["usage"],c["usage"]))
    def totals(i):
        if samples:
            return {k:sum(row[i][k] for row in samples) for k in samples[0][i]}
    return dict(cutoff=stamp(cutoff),reads=n,distinct=len(fresh),seen_before=len(earlier),
                pairs=len(samples),before=totals(0),after=totals(1))


def work_window(db,role,release,*,historical=False,closed=False):
    """Last lead turn to observed activity only. Never charge the prior turn or a role twice."""
    lead,=db.execute("SELECT tid FROM files WHERE lane=? AND parent IS NULL",(role,)).fetchone()
    if closed:
        # A normal stage cannot see its own successful return or the final response of that turn.
        # Resolve the last completed one from the next observation, without polling.
        latest=db.execute("""SELECT turn,start,end,result FROM turns JOIN marks USING(tid)
            WHERE tid=? AND result='completed' AND kind='brief_stage' AND ts BETWEEN start AND end
            AND value=? ORDER BY start DESC LIMIT 1""",(lead,json.dumps([release,None]))).fetchone()
    else:
        latest=db.execute("SELECT turn,start,end,result FROM turns WHERE tid=? ORDER BY start DESC LIMIT 1",(lead,)).fetchone()
    if not latest:
        return None
    turn,start,end,status=latest
    through=db.execute("SELECT MAX(ts) FROM usage WHERE tid=? AND turn=?",(lead,turn)).fetchone()[0]
    if not through or start>through or (end is not None and through>end):
        return None
    checks=list(db.execute("""SELECT m.ts,m.value,b.value FROM marks m LEFT JOIN marks b
        ON b.tid=m.tid AND b.id=m.id AND b.ts=m.ts AND b.kind='brief_check'
        WHERE m.tid=? AND m.kind='observer_check' AND m.ts>=? AND m.ts<=? ORDER BY m.ts""",(lead,start,through)))
    first=next(((t,json.loads(v)[1]) for t,v,brief in checks
                if json.loads(v)[0]==release and (historical or v==brief)),None)
    if not first or not audit.version(first[1]):
        return None
    at,pin=first
    if closed and not db.execute("""SELECT 1 FROM marks WHERE tid=? AND kind='brief_stage'
            AND value=? AND ts>? AND ts<=?""",(lead,json.dumps([release,None]),at,end)).fetchone():
        return None
    rows=list(db.execute("""SELECT ts,turn,model,effort,input,cached,output,reasoning,total,rid,tid FROM usage
        JOIN files USING(tid) WHERE lane=? AND ts BETWEEN ? AND ? ORDER BY ts,rid""",(role,start,through)))
    if not rows or any(r[-1]==lead and r[1]!=turn for r in rows):
        return None
    # This only counts repeat attempts after a non-zero exit. Ordinary repetitions are separate.
    last={}
    seen=set()
    commands=failed=again=huge=same=0
    for tid,t,value in db.execute("""SELECT tid,ts,value FROM marks JOIN files USING(tid)
            WHERE kind='command' AND lane=? AND ts BETWEEN ? AND ? ORDER BY ts,id""",(role,start,through)):
        details=json.loads(value)
        sig,kind,size,rc=details[:4]
        if type(rc) is not int:
            continue
        key=(tid,sig)
        commands+=1
        failed+=int(rc!=0)
        if key in last and last[key][0]<t and last[key][1]!=0:
            again+=1
        last[key]=(t,rc)
        if kind=="read" and size>=8000:
            huge+=1
            if role=="engine" and len(details)>4 and details[4]:
                same+=int((sig,details[4]) in seen)
                seen.add((sig,details[4]))
    return dict(start=stamp(start),check=stamp(at),through=stamp(through),turn_status=status,
                **({"ended":stamp(end)} if closed else {}),
                usage=tokens(rows),children=sum(r[-1]!=lead for r in rows),
                after_check=tokens([r for r in rows if r[0]>at]),commands=commands,failed_commands=failed,
                retry_after_failure=again,large_reads=huge,identical_large=same if role=="engine" and seen else None,
                response=response_anchor(db,lead,turn,at,pin,through),
                binding=audit.fingerprint(sorted((r[9],r[2],r[3],r[4],r[6]) for r in rows)))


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
        edits={key:dict(incomplete=0,unclassified=0,hints={}) for key in ("lead","children")}
        # Use the existing, deduplicated local index. One ten-minute cell per actor class.
        activity=collections.defaultdict(collections.Counter)
        scope = []
        lead = next((x[0] for x in rows if x[1]==side and not x[2]),None)
        if not lead:
            continue
        checks = []
        policy_outputs = []
        used = []
        assignments=[]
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
            actor="children" if parent else "lead"
            def cell(t):
                return activity[t//600000*600000,actor]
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
                        if state in ("completed","failed"):
                            cell(end)["child_"+state]+=1
                turns.append(dict(start=stamp(start),end=stamp(end),status=state,reason=why,
                                  usage=tokens([c for c in calls if c[1]==key])))
            for c in calls:
                scope.append((statuses.get(c[1],"unknown"),c))
                cell(c[0]).update(calls=1,fresh=c[4]-c[5],output=c[6])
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
            for k,t,_,state,_ in acts:
                if k=="spawn_agent" and state=="created":
                    cell(t)["spawned"]+=1
                elif k=="followup_task" and state=="accepted":
                    cell(t)["followup"]+=1
            waits = [(a,b) for k,a,b,_,_ in acts if k in ("wait","wait_agent","sleep") and b]
            tool_stats.update(action_types)
            if not parent:
                assignments=[(done,k) for k,t,done,state,_ in acts if done and
                             ((k=="spawn_agent" and state=="created") or (k=="followup_task" and state=="accepted"))]
                # A request by this role, never a worker wait or a gap between messages.
                sleep = next((dict(at=stamp(t),returned=stamp(done) if done and done>=t else None)
                              for k,t,done,_,_ in reversed(acts) if k=="sleep" and t>=since),None)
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
                elif not parent and kind=="routine_check":
                    collector,revision,mode=json.loads(v)
                    used.append(dict(at=stamp(t),kind=kind,collector=collector,revision=revision,mode=mode))
                elif not parent and kind=="idea_stage":
                    collector,ids=json.loads(v)
                    used.append(dict(at=stamp(t),kind=kind,collector=collector,ids=ids))
                elif kind == "file_change":
                    cell(t)["edits" if amount else "incomplete"]+=1
                    side_edits=edits["children" if parent else "lead"]
                    if not amount:
                        side_edits["incomplete"]+=1
                        continue
                    hint,_,op=(v or "").partition(":")
                    if hint not in EDIT_GROUPS or op not in EDIT_OPS or type(t) is not int or not 0<t<253402300799000:
                        side_edits["unclassified"]+=1
                        continue
                    row=side_edits["hints"].setdefault(hint,dict(last=0))
                    row[op]=row.get(op,0)+1
                    row["last"]=max(t,row["last"])
                elif kind=="operation_class" and v in OPERATIONS:
                    cell(t)["cmd_"+v]+=1
                elif kind == "command":
                    data=json.loads(v)
                    cell(t)["commands"]+=1
                    if data[3] is None:
                        cell(t)["exit_unknown"]+=1
                    elif data[3]!=0:
                        cell(t)["nonzero"]+=1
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
        # Only counters, anchored to the latest observed root check. No extra session reads.
        window=None
        start=max((ms(e["at"]) for e in used if e["kind"]=="observer_check"),default=None)
        if start and start>=since:
            ends=[r[0] for r in samples]+[t for t,_,_ in commands]+[t for t,_ in assignments]
            ends.extend(t for receipts in delivery.values() for t in receipts)
            through=max([start,*ends])
            subset=[r for r in commands if start<r[0]<=through]
            flags=hints(subset)
            window=dict(start=stamp(start),through=stamp(through),commands=len(subset),
                        spawned=sum(t>start and k=="spawn_agent" for t,k in assignments),
                        continued=sum(t>start and k=="followup_task" for t,k in assignments),
                        returns=sum(t>start for receipts in delivery.values() for t in receipts),
                        **{k:flags[k] for k in ("three_errors","large_repeats","identical_after_first")})
        views[side] = dict(behavior=window,threads=len(results),children=sum(1 for x in results if x["parent"]),agents=results,
                           all=tokens(samples),since=tokens([x for x in samples if x[0]>=since]),
                           first=stamp(min((x[0] for x in samples),default=None)),last=stamp(max((x[0] for x in samples),default=None)),
                           models=groups(samples,lambda c:c[2]),efforts=groups(samples,lambda c:c[3]),
                           categories={key:tokens(v) for key,v in buckets.items()},checks=checks,coordination_outputs=policy_outputs,
                           observed_boundaries=used,edits=edits,lead_sleep=sleep,
                           activity_cells=[(t,key,dict(activity[t,key])) for t,key in sorted(activity)],
                           hourly=groups(samples, lambda c:stamp(c[0])[:13]),by_turn_result=by_status,dispatch=issued,
                           child_config=dict(config),spawn_efforts=dict(collections.Counter(v[1] for v in start_info.values())),
                           local_returns=dict(first=stamp(min(starts)),**footprint) if starts else None,
                           quality=dict(errors),tools=dict(tool_stats),meter=dict(meter),receipt_ms=distribution(lag),
                           finished_windows=sweep(lane_windows),worker_windows=sweep(worker_windows),after=sweep(spans),hints=hints(commands))
    return dict(schema=1,since=stamp(since),lanes=views,combined=sweep(all_windows))
