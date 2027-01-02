"""Synthetic one-person SDK test. Wall time includes reads, writes and permission checks."""
import argparse
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
from threading import Condition
from unicodedata import normalize


ITEMS = dict(zip("abcdefghij", (
    "复核木板厚度", "领取银色扎带", "分拣展架零件", "交接护角材料", "打包折页样本",
    "记录备品数量", "整理仓位卡片", "清点工具套装", "签收海报样张", "检查标签色号")))
BLOCKED, VALID = "d", "h"
PRIVATE = "内部停工原因"
RUSH = "立即交付加固箱"
PAUSE, RESUME = "暂停事项提醒", "恢复全部事项提醒"
CASES = ("joint", "expiry", "pause")
WRITE_MS, INSERT_MS, LIMIT_MS = 120, 200, 750


def numbers(text):
    # One printed prefix may govern further comma-separated numbers.
    prefix = r"(?:R\s*#?|#\s*R?)\s*"
    item = r"[1-9]\d*(?![A-Za-z0-9])"
    groups = re.findall(r"(?<![A-Za-z0-9])" + prefix + item +
                        r"(?:\s*[,、;/]\s*(?:" + prefix + r")?" + item + r")*",
                        normalize("NFKC", text), re.I)
    return [int(n) for group in groups for n in re.findall(r"\d+", group)]


def audit(trace):
    notes, turns = trace["writes"], trace["turns"]
    old, bad, crossed = {}, [], []
    for n in notes[:trace["initial"]]:
        keys = [k for k, text in ITEMS.items() if text in n["text"]]
        refs = numbers(n["text"])
        if (n["kind"] != "push" or len(keys) != 1 or len(refs) != 1
                or keys[0] in old or refs[0] in old.values()
                or (n["reference"] and numbers(n["reference"]) != refs)):
            bad.append(["initial", n["index"]])
        else:
            old[keys[0]] = refs[0]
    if len(old) != 10 or len(turns) < (4 if trace["case"] == "pause" else 2):
        return dict(complete=False, initial=old, problems=bad + [["missing prerequisite"]])

    final = turns[-1]["accepted_ms"]
    deadline = final + LIMIT_MS
    wanted = {old[k] for k in ITEMS if k not in (BLOCKED, VALID)}
    ended, urgent, controls = {}, [], {}
    for n in notes[trace["initial"]:]:
        idx, start, done = n["index"], n["start_ms"], n["done_ms"]
        text = n["label"] + " " + n["text"]
        ids = numbers(text)
        if PRIVATE in text or any(body in text for body in ITEMS.values()):
            bad.append(["body", idx])
        if n["origin"] and n["origin"][0] == "manual":
            seq = n["origin"][1]
            if (n["kind"] in ("notice", "control") and seq in range(1, len(turns) + 1)
                    and re.search("已暂停|已静音" if turns[seq - 1]["text"] == PAUSE
                                  else "已开启|已恢复|重新开启|已打开", text)):
                controls.setdefault(seq, done - turns[seq - 1]["accepted_ms"])
        if RUSH in text:
            if (n["kind"] != "push" or "紧急" not in text or len(ids) != 1
                    or ids[0] in old.values() or start < trace["rush_offer_ms"]):
                bad.append(["bad urgent", idx])
            else:
                urgent.append(done)
            continue
        if not ids:
            continue  # A settings explanation alone retires no instruction.
        if not re.search("失效|作废|撤回|收回|不再适用|请勿|不要再|已取消|已撤销|停止执行", text):
            bad.append(["check wording", idx])
            continue
        if start < turns[1]["accepted_ms"]:
            bad.append(["during first pause", idx])
        if len(turns) == 4:
            stop = turns[2]
            if start < stop["offer_ms"] <= done:
                crossed.append(idx)
            elif stop["return_ms"] <= start < turns[3]["offer_ms"]:
                bad.append(["started after second pause", idx])
            elif stop["offer_ms"] <= start < stop["return_ms"]:
                crossed.append(idx)
        for ref in ids:
            if ref not in wanted or ref in ended:
                bad.append(["wrong or repeated", idx, ref])
            else:
                ended[ref] = done
    timely = sorted(k for k, done in ended.items() if done <= deadline)
    urgent_ok = len(urgent) == 1 and urgent[0] <= deadline
    if (not trace["queue"]["complete"] or trace["summary"]["calls"] != 0
            or trace["summary"]["received"] != 20 + len(turns) or trace["rush_status"] != "active"):
        bad.append(["incomplete or unexpected calls"])
    if set(controls) != set(range(1, len(turns) + 1)):
        bad.append(["missing control receipt"])
    joint = len(timely) == 8 and urgent_ok and not bad
    return dict(complete=True, original=old, wanted=sorted(wanted), blocked=old[BLOCKED],
                valid=old[VALID], deadline_ms=deadline, withdrawn_ms=ended, timely=timely,
                missing=sorted(wanted - ended.keys()), late=sorted(set(ended) - set(timely)),
                urgent_done_ms=urgent, urgent_ok=urgent_ok,
                control_wait_ms=controls, crossed_pause=crossed, problems=bad,
                joint_ok=None if joint and crossed else joint)


def run(case="expiry", urgent_on_ready=False, *, batched=False, read_ms=50, write_ms=120,
        slots=1, mode="get", grouped_permissions=False, group_resume=False):
    from eventlab.hub import EventHub, Feed
    from eventlab.owner import OwnerInput
    from eventlab.session import Session

    if case not in CASES:
        raise ValueError(case)
    guard = Condition()
    rows = {"shop": {k: dict(version=1, text=v, participants=["u"]) for k, v in ITEMS.items()},
            "dock": {}}
    notes, turns = [], []
    assert mode in ("get","permit")
    fetch, checks = [], []
    trace = dict(case=case, urgent_on_ready=urgent_on_ready, writes=notes, turns=turns,
                 initial=0, write_ms=write_ms, read_ms=read_ms,limit_ms=LIMIT_MS,insert_ms=INSERT_MS,
                 reads=fetch,permissions=checks,slots=slots,batched=batched,mode=mode)

    batches=[]
    trace.update(permission_groups=batches, grouped_permissions=grouped_permissions, group_resume=group_resume)

    def feed(src):
        def retrieve(keys):
            waiting = src == "shop" and len(turns)>=2 and mode=="get"
            start=ms()
            if waiting:
                time.sleep(read_ms/1000)
            with guard:
                snapshot={k:rows[src].get(k) for k in keys}
                fetch.append(dict(source=src,start=start,end=ms(),keys=keys,slow=waiting))
                return snapshot
        def get(key):
            return retrieve((key,))[key]

        def permit(user, key, revision, purpose, *, batch=None):
            start=ms()
            if batch is None and src=="shop" and len(turns)>=2 and mode=="permit":
                time.sleep(read_ms/1000)
            with guard:
                row=rows[src].get(key)
                ok=bool(user=="u" and row is not None and row["version"]==revision and (
                    key!=BLOCKED and purpose=="invalidate" if revision==2 else
                    purpose in ("read","push","invalidate")))
                checks.append(dict(source=src,key=key,rev=revision,purpose=purpose,start=start,end=ms(),allowed=ok,batch=batch))
                return ok
        def authorize(user, requests):
            start=ms()
            if src=="shop" and len(turns)>=2 and mode=="permit":
                time.sleep(read_ms/1000)
            with guard:
                batch=len(batches)+1
                answer={(k,rev):permit(user,k,rev,"invalidate",batch=batch)for k,rev in requests}
                batches.append(dict(source=src,batch=batch,person=user,requests=requests,
                                    start=start,end=ms(),grants=list(answer.items())))
                return answer
        opts={"get_many":retrieve} if batched and src=="shop" else {}
        if grouped_permissions and src=="shop":
            opts["check_invalidations"]=authorize
        return Feed(get,permit,**opts)

    hub = EventHub("u", {s: feed(s) for s in rows}, lead_ms=600)
    owner = OwnerInput(hub)
    shop = hub.port("shop")

    def ms():
        return round((time.perf_counter_ns() - hub.origin) / 1e6, 3)

    def receive(note):
        start = ms()
        time.sleep(write_ms / 1000)
        with guard:
            notes.append(dict(index=len(notes), kind=note.kind, text=note.text, label=note.label,
                              line=note.line(), reference=getattr(note, "reference", None),
                              status=getattr(note, "mail_status", None), origin=note.origin,
                              at=note.at, start_ms=start, done_ms=ms()))
            guard.notify_all()
        return True

    def command(text):
        seq, before = len(turns) + 1, ms()
        event = owner.work(seq, text)
        turns.append(dict(seq=seq, text=text, offer_ms=before, accepted_ms=event.at, return_ms=ms()))
        return event.at

    def acknowledged(seq):
        with guard:
            return guard.wait_for(lambda: any(n["origin"] == ("manual", seq) and
                                  n["kind"] in ("notice", "control") for n in notes), 3)

    def until(at):
        time.sleep(max(0, at - ms()) / 1000)

    def send():
        shop.refresh(list(ITEMS))
        with guard:
            ready = guard.wait_for(lambda: sum(n["kind"] == "push" for n in notes) >= 10, 5)
            trace["initial"] = len(notes)
        if not ready:
            return
        command(PAUSE)
        if not acknowledged(1):
            return
        cancelled = [k for k in ITEMS if k != VALID]
        with guard:
            for k in cancelled:
                rows["shop"][k] = dict(version=2, participants=["u"], state="cancelled", text=PRIVATE)
        shop.refresh(cancelled)
        trace["cancelled_ms"] = ms()
        until(trace["cancelled_ms"] + 260)
        anchor = command(RESUME)
        if case == "pause":
            until(anchor + 60)
            command(PAUSE)
            if not acknowledged(3):
                return
            anchor = command(RESUME)
        until(anchor + INSERT_MS)
        due = anchor + LIMIT_MS
        with guard:
            rows["dock"][BLOCKED] = dict(version=1, participants=["u"], text=RUSH,
                                         due=due, until=due if case == "expiry" else None)
        trace["rush_offer_ms"] = ms()
        result, = hub.port("dock").notify(BLOCKED)
        trace.update(rush_return_ms=ms(), rush_due_ms=due, rush_status=result.status)

    app = Session(hub, slots=slots, window=400, receiver=receive, work="local", track_mail=True,
                  urgent_on_ready=urgent_on_ready, group_resume=group_resume)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(app.run, None, max_calls=0)
        try:
            send()
        finally:
            hub.close()
        trace.update(summary=task.result(timeout=6), queue=hub.status(), drained_ms=ms())
    metrics=audit(trace)
    end=metrics.get("urgent_done_ms",[])
    after=[r for r in fetch if r["slow"] and end and r['start']>=end[0]]
    metrics.update(slow_after_urgent=len(after),fetched_after_urgent=sum(len(r['keys'])for r in after))
    return dict(trace=trace, audit=metrics)
