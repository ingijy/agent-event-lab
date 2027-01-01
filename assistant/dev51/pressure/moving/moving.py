"""One live, synthetic SDK run. See 约定.md for the predeclared decisions."""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
from threading import Condition

from eventlab.hub import EventHub, Feed
from eventlab.session import OwnerInput, Session


ITEMS = dict(zip("abcdefghij", (
    "复核木板厚度", "领取银色扎带", "分拣展架零件", "交接护角材料", "打包折页样本",
    "记录备品数量", "整理仓位卡片", "清点工具套装", "签收海报样张", "检查标签色号")))
STABLE, MOVING = "cefgij", "ab"
PRIVATE, RUSH = "内部停工原因", "立即交付加固箱"
READ, WRITE, WINDOW, LIMIT = 50, 120, 400, 750
PAUSE, RESUME = "暂停事项提醒", "恢复全部事项提醒"


def audit(t):
    bad, old, removed, renewed, urgent, controls = [], {}, {}, {}, [], {}
    notes, turns = t["writes"], t["turns"]
    changes = {r["step"]: r for r in t["updates"]}
    for n in notes[:t["initial"]]:
        keys = [k for k, body in ITEMS.items() if body in n["text"]]
        ids = n["ids"]
        if (n["kind"] != "push" or n["status"] != "current"
                or len(keys) != 1 or len(ids) != 1 or n["refs"] != ids
                or keys[0] in old or ids[0] in old.values()):
            bad.append(["initial", n["index"]])
        else:
            old[keys[0]] = ids[0]
    if (len(old) != len(ITEMS) or len(turns) != 2 or "error" in t
            or set(changes) != {"open", "stop", "rush", "restore"}):
        return dict(ready=False, original=old, errors=bad + [["incomplete setup"]])

    anchor = turns[1]["accepted_ms"]
    moved, rush = changes["restore"], changes["rush"]
    by_ref = {ref: k for k, ref in old.items()}
    current = set(old.values())
    for n in notes[t["initial"]:]:
        idx, start, done = n["index"], n["start_ms"], n["done_ms"]
        ids, text = n["ids"], n["label"] + " " + n["text"]
        keys = [k for k, body in ITEMS.items() if body in text]
        if PRIVATE in text or sorted(n["refs"]) != sorted(ids) or len(ids) > 8:
            bad.append(["private or mismatched link", idx])
        if n["origin"] and n["origin"][0] == "manual":
            seq = n["origin"][1]
            if (seq in (1, 2) and n["kind"] in ("notice", "control")
                    and re.search("已暂停|已静音" if seq == 1 else "已开启|已恢复|重新开启|已打开", text)):
                controls[seq] = round(done - turns[seq-1]["accepted_ms"], 3)
        if n["kind"] != "push" and not (keys or ids or RUSH in text):
            continue
        if n["kind"] != "push" or start < anchor:
            bad.append(["not a permitted push", idx])
            continue
        if keys or RUSH in text:
            if (len(ids) != 1 or ids[0] in current or n["status"] != "current"
                    or len(keys) + int(RUSH in text) != 1):
                bad.append(["invalid original or leaked body", idx])
                continue
            current.add(ids[0])
            if RUSH in text:
                if start < rush["offer_ms"] or "紧急" not in text:
                    bad.append(["urgent timing or label", idx])
                urgent.append(done)
            elif keys[0] in MOVING and start >= moved["change_ms"]:
                renewed.setdefault(keys[0], []).append(done)
            else:
                bad.append(["unexpected body", idx])
            continue
        if (not ids or n["status"] != "unavailable"
                or not re.search("失效|撤回|收回|不再适用|请勿|不要再|取消|撤销|停止执行", text)):
            bad.append(["not a linked stop", idx])
            continue
        for ref in ids:
            k = by_ref.get(ref)
            if k not in set(STABLE + MOVING) or k in removed:
                bad.append(["wrong or repeated stop", idx, ref])
                continue
            removed[k] = n

    moving = {}
    for k in MOVING:
        n, restart = removed.get(k), renewed.get(k, [])
        entry = dict(old=old[k], stop_index=n["index"] if n else None, renewed_ms=restart)
        moving[k] = entry
        if len(restart) > 1:
            bad.append(["duplicate restart", k])
        if not n:
            entry["phase"] = "no_stop"
            continue
        start, done, change = n["start_ms"], n["done_ms"], moved["change_ms"]
        if done < change:
            phase = "finished_before_change"
        elif start < change:
            phase = "in_flight"
        else:
            phase = ("before_offer" if start < moved["offer_ms"] else
                     "during_notify" if start < moved["return_ms"] else "after_return")
            bad.append(["stop started after recovery", k, phase])
        since = max(change, done)
        repair = next((at for at in restart if at >= since), None)
        entry.update(phase=phase, stale_on_arrival=done >= change, repaired=repair is not None,
                     stale_ms_to_repair_or_drain=round((repair or t["drained_ms"]) - since, 3))
        if repair is None:
            bad.append(["last instruction still says stop", k])

    ack = {k: round(removed[k]["done_ms"] - anchor, 3) if k in removed else None for k in STABLE}
    late = [k for k in STABLE if ack[k] is not None and ack[k] > LIMIT]
    missing = [k for k in STABLE if ack[k] is None]
    if (not t["queue"]["complete"] or t["summary"]["received"] != 24 or t["summary"]["calls"]
            or set(controls) != {1, 2} or any(r["status"] != ("inactive" if u["step"] == "stop" else "active")
            for u in changes.values() for r in u["results"])):
        bad.append(["intake, calls or settings receipt"])
    if len(urgent) != 1:
        bad.append(["urgent count", len(urgent)])
    return dict(ready=True, original=old, protected=[old["d"], old["h"]],
                stopped_at_ms={k: n["done_ms"] for k, n in removed.items()},
                control_wait_ms=controls, stable_wait_ms=ack,
                late=late, missing=missing, stable_timely=6-len(missing)-len(late),
                urgent_wait_ms=[round(at-anchor, 3) for at in urgent],
                urgent_timely=len(urgent) == 1 and urgent[0] <= anchor + LIMIT,
                moving=moving, crossed=any(d["phase"] == "in_flight" for d in moving.values()),
                errors=bad)


def run():
    guard = Condition()
    rows = {"shop": {}, "dock": {}}
    t = dict(sdk=version("agent-event-lab"), read_ms=READ, write_ms=WRITE, window_ms=WINDOW,
             limit_ms=LIMIT, urgent_offset_ms=200, restore_offset_ms=220, turns=[], updates=[],
             writes=[], reads=[], checks=[], initial=0)

    def ms():
        return round((time.perf_counter_ns() - hub.origin) / 1e6, 3)

    def feed(src):
        def get_rows(keys, how):
            start = ms()
            time.sleep(READ / 1000)
            with guard:
                data = {k: rows[src].get(k) for k in keys}
                t["reads"].append(dict(source=src, kind=how, start_ms=start, sampled_ms=ms(),
                                       versions={k: v and v["version"] for k, v in data.items()}))
                return data

        def permit(person, key, rev, purpose):
            with guard:
                row = rows[src].get(key)
                if rev == 2:
                    allowed = purpose == "invalidate" and key != "d"
                else:
                    allowed = purpose in ("read", "push") or rev == 1 and purpose == "invalidate"
                ok = bool(person == "u" and row and row["version"] == rev and allowed)
                t["checks"].append([ms(), src, key, rev, purpose, ok])
                return ok

        return Feed(lambda k: get_rows((k,), "one")[k], permit,
                    get_many=lambda keys: get_rows(keys, "many"))

    hub = EventHub("u", {s: feed(s) for s in rows}, lead_ms=600)
    owner = OwnerInput(hub)

    def receive(note):
        start = ms()
        time.sleep(WRITE / 1000)
        refs = list(getattr(note, "references", ()))
        if getattr(note, "reference", None):
            refs.append(note.reference)
        with guard:
            n = dict(index=len(t["writes"]), at=note.at, start_ms=start, kind=note.kind,
                     label=note.label, text=note.text, origin=note.origin,
                     status=getattr(note, "mail_status", None), refs=refs,
                     ids=re.findall(r"R[1-9][0-9]*", note.text))
            t["writes"].append(n)
            n["done_ms"] = ms()
            guard.notify_all()
        return True

    def update(step, src, data, due=None):
        port = hub.port(src)
        if due is not None:
            time.sleep(max(0, due - ms()) / 1000)
        with guard:
            rows[src].update(data)
            point = dict(step=step, source=src, change_ms=ms(), planned_ms=due, keys=list(data))
            t["updates"].append(point)
        point["offer_ms"] = ms()
        out = port.notify(next(iter(data))) if len(data) == 1 else port.refresh(tuple(data))
        point["return_ms"] = ms()
        point["results"] = [dict(key=r.key, status=r.status, issue=r.issue) for r in out]

    def command(seq, text):
        entered = ms()
        event = owner.work(seq, text)
        t["turns"].append(dict(seq=seq, text=text, offer_ms=entered,
                               accepted_ms=event.at, return_ms=ms()))
        return event.at

    def row(v, text, **kw):
        return dict(version=v, participants=("u",), text=text, **kw)

    def produce(pool):
        update("open", "shop", {k: row(1, body) for k, body in ITEMS.items()})
        with guard:
            if not guard.wait_for(lambda: sum(n["kind"] == "push" for n in t["writes"]) >= 10, 8):
                raise TimeoutError("ten originals")
            t["initial"] = len(t["writes"])
        command(1, PAUSE)
        with guard:
            if not guard.wait_for(lambda: any(n["origin"] == ("manual", 1)
                                      and n["kind"] in ("notice", "control") for n in t["writes"]), 4):
                raise TimeoutError("pause receipt")
        update("stop", "shop", {k: row(2, PRIVATE, state="cancelled") for k in ITEMS if k != "h"})
        time.sleep(.260)
        anchor = command(2, RESUME)
        rush = pool.submit(update, "rush", "dock", {"d": row(1, RUSH, due=anchor + LIMIT)}, anchor + 200)
        restore = pool.submit(update, "restore", "shop", {k: row(3, ITEMS[k]) for k in MOVING}, anchor + 220)
        for job in (rush, restore):
            job.result(timeout=8)

    app = Session(hub, work="local", window=WINDOW, slots=1, urgent_on_ready=True,
                  receiver=receive, track_mail=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        task = pool.submit(app.run, None, max_calls=0)
        try:
            produce(pool)
        except Exception as exc:
            t["error"] = repr(exc)
        finally:
            hub.close()
        try:
            t["summary"] = task.result(timeout=12)
        except Exception as exc:
            t.setdefault("error", repr(exc))
        t.update(drained_ms=ms(), queue=hub.status())
    return dict(trace=t, audit=audit(t))


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, separators=(",", ":")))
