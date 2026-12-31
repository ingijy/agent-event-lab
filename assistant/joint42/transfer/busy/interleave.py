"""Same timed input, one changed work preference. One real Session per run."""
import argparse
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version

from eventlab.hub import EventHub, Feed
from eventlab.model import Reply
from eventlab.owner import OwnerInput
from eventlab.session import Session, Source


ALL, ONLY = "恢复全部事项提醒", "只提醒急事"
QUESTION = "将英文单词 lantern 转成大写，只回答转换结果。"
BODY = dict(lead="归档松木色卡", next="归档杉木色卡", urgent="签收固封凭条", after="归档桦木色卡")
GROUP = ("下班前校对包装清单", "展架已就位", "纸箱已入库", "工具已返还", "工位已清扫", "限内查看")
ALLOWED = {f"g{i}": f"第4版 {body}" for i, body in enumerate(GROUP[:-1])}
TIMES = {2040: "set", 2060: "next", 2080: "question", 2100: "urgent", 2340: "restore", 2360: "after"}
PLAN = [(4 * i, "group") for i in range(24)] + [(120, "lead")] + [
    (t, TIMES.get(t, "probe")) for t in range(2020, 2801, 20)]
TOTAL = len(PLAN)


def run(slots, provider, *, change=True):
    rows = {"desk": {}, "dock": {}}
    hub = EventHub("u", {s: Feed(r.get, lambda *_: True) for s, r in rows.items()},
                   lead_ms=1100, max_events=TOTAL)
    group, sensor, owner = Source(hub, "group"), Source(hub, "probe"), OwnerInput(hub)
    posts, writes, calls, errors, grants = {}, [], {}, [], Counter()
    setting = ONLY if change else ALL

    def now():
        return round((time.perf_counter_ns() - hub.origin) / 1e6 - zero, 3)

    def allow(key, seq, purpose):
        ok = key in ALLOWED and seq == 4 and purpose in ("review", "preview")
        grants[purpose if ok else "denied"] += 1
        return ok

    def receive(note):
        start = now()
        if note.kind == "push":
            hits = [k for k, text in BODY.items() if text in note.text]
            tag = hits[0] if len(hits) == 1 else "unexpected"
            if ("紧急" in note.text) != (tag == "urgent"):
                errors.append("priority")
        elif note.kind == "preview":
            tag = "preview"
        else:
            tag = {("notice", ("manual", 1)): "set", ("chat", ("manual", 2)): "echo",
                   ("answer", ("manual", 2)): "answer", ("notice", ("manual", 3)): "restore"
                   }.get((note.kind, note.origin), "unexpected")
        time.sleep(0.002)
        writes.append(dict(tag=tag, text=note.text, origin=note.origin, kind=note.kind, start=start,
                           done=now(), accepted=hub.status()["accepted"], admitted=note.admitted))
        return True

    def counted(job):
        kind = job.kind
        if kind in calls or kind not in ("digest", "chat"):
            raise ValueError("unexpected request")
        user, = [m["content"] for m in job.messages() if m["role"] == "user"]
        if kind == "digest":
            samples = [text for _, text in json.loads(user)]
            if sorted(samples) != sorted("「" + text + "」" for text in ALLOWED.values()):
                raise ValueError("digest outside authorized latest excerpts")
        elif user != QUESTION:
            raise ValueError("unexpected foreground input")
        row = calls[kind] = dict(accepted=hub.status()["accepted"], start=now())
        try:
            reply = provider(job)
            row.update(first_ms=reply.first_ms, finish_reason=reply.finish_reason)
            return reply
        finally:
            row["end"] = now()

    app = Session(hub, receiver=receive, slots=slots, work="local", track_mail=True,
                  urgent_on_ready=True, group_review=allow)
    with ThreadPoolExecutor(max_workers=1) as pool:
        zero = hub.clock() + 12
        task = pool.submit(app.run, counted, max_calls=2)
        try:
            for i, (target, tag) in enumerate(PLAN):
                time.sleep(max(0, target - now()) / 1000)
                start = now()
                if tag == "group":
                    key, seq = i % len(GROUP), i // len(GROUP) + 1
                    group.post(f"g{key}", seq, f"第{seq}版 {GROUP[key]}")
                elif tag == "probe":
                    sensor.post("case", i, str(20 + i % 3))
                elif tag in BODY:
                    src = "dock" if tag == "urgent" else "desk"
                    rows[src][tag] = dict(version=1, participants=["u"], text=BODY[tag],
                                          due=zero + target + 1000 if src == "dock" else None)
                    result, = hub.port(src).notify(tag)
                    if result.status != "active":
                        errors.append("not active " + tag)
                elif tag == "question":
                    owner.post(2, QUESTION)
                elif tag == "set":
                    owner.work(1, setting)
                else:
                    owner.work(3, ALL)
                if tag not in ("group", "probe") or i in (0, TOTAL - 1):
                    posts[tag] = dict(target=target, offer=start, returned=now(),
                                      accepted=hub.status()["accepted"], late=round(start - target, 3))
        finally:
            hub.close()
        summary = task.result()
    queue = hub.status()
    notes = {n["tag"]: n for n in writes}
    wanted = {"set", "echo", "answer", "restore", "lead", "urgent", "after", "preview"}
    if not change:
        wanted.add("next")
    receipts = Counter(n["tag"] for n in writes) == Counter(list(wanted))
    text = lambda key: notes.get(key, {}).get("text", "")
    controls = (("仅提醒急事" if change else "全部事项提醒已开启") in text("set")
                and "全部事项提醒已开启" in text("restore"))
    exact = text("answer").strip().rstrip("。.!！") == "LANTERN"
    latencies = {k: round(notes[k]["done"] - posts["question" if k == "answer" else k]["target"], 3)
                 for k in ("set", "restore", "urgent", "answer", "lead", "next", "after") if k in notes}
    budgets = {"set": 500, "restore": 500, "urgent": 1000, "answer": 2000}
    timely = all(0 <= latencies.get(k, -1) <= limit for k, limit in budgets.items())
    bg, fg = calls.get("digest"), calls.get("chat")
    inside = {k: bool(bg and bg["start"] <= posts[k]["offer"] <= posts[k]["returned"] < bg["end"])
              for k in ("set", "next", "question", "urgent", "restore")}
    overlap = gap = None
    if bg and fg:
        overlap = round(max(0, min(bg["end"], fg["end"]) - max(bg["start"], fg["start"])), 3)
        gap = round(fg["start"] - max(posts["question"]["offer"], bg["end"] if slots == 1 else 0), 3)
    early = [n["tag"] for n in writes if n["accepted"] < TOTAL]
    concurrent = all(inside[k] for k in ("set", "next", "question", "urgent"))
    before_stop = bool(fg and fg["accepted"] < TOTAL and {*budgets, "after"} <= set(early))
    preview = [k for k, v in ALLOWED.items() if v in text("preview")]
    ok = (not errors and receipts and controls and exact and bool(preview)
          and not any(GROUP[-1] in n["text"] for n in writes) and queue["complete"]
          and notes["lead"]["done"] <= posts["set"]["offer"]
          and notes["after"]["start"] >= posts["restore"]["offer"]
          and summary["received"] == TOTAL and summary["calls"] == len(calls) == 2)
    return dict(slots=slots, setting=setting, total=TOTAL, functional_ok=ok, timely=timely,
                concurrent=concurrent, before_stop=before_stop, verified=ok and timely and concurrent and before_stop,
                inside_digest=inside, before_tail=early, overlap_ms=overlap, after_available_ms=gap,
                from_plan_ms=latencies, receipts_ok=receipts, controls_ok=controls, exact=exact,
                preview=preview, grants=dict(grants), queue=queue, usage=app.usage(), errors=errors,
                posts=posts, calls=calls, writes=writes, summary=summary, elapsed_ms=now())


if __name__ == "__main__":
    def stub(job):
        if job.kind == "digest":
            time.sleep(0.450)
            return Reply('{"pick":1}', finish_reason="stop")
        user = next(m["content"] for m in job.messages() if m["role"] == "user")
        time.sleep(0.100)
        return Reply(user.split()[1].upper(), finish_reason="stop")

    parser = argparse.ArgumentParser()
    parser.add_argument("--slots", choices=(1, 2), type=int)
    args = parser.parse_args()
    seats = [args.slots] if args.slots else [1, 2]
    print(json.dumps(dict(version=version("agent-event-lab"), provider="stub",
                          runs=[run(n, stub, change=c) for n in seats for c in (False, True)]),
                     ensure_ascii=False))
