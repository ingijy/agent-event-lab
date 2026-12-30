"""B2 · in-memory public adapter. Importing this module runs no trial."""
from bisect import bisect_left, bisect_right
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
import json
import re
from threading import Condition, Event, RLock, Thread, local
from time import perf_counter_ns

ME, PEER, PORT = "min", "zhou", "kiosk"
LIMIT_US = 100_000
READINGS = (("count", "deck", "看台区 · 入场人数（人）"),
            ("count", "lawn", "草坪区 · 入场人数（人）"))
TITLE = dict(base="把听障观众用的路线卡放到问询处",
             quiet="会后整理志愿者留言册",
             signed="共同签收两套便携字幕屏",
             held="启用尚待许可的片尾访谈",
             cue="将无障碍字幕切入露天主屏",
             late="收回看台区的借用坐垫")
NEWS = ("周六上午九点，河边书屋开放旧书交换角，请带一本完整的闲书来。",
        "周六下午两点，邻里花房教大家移栽薄荷，工具和花盆由花房提供。",
        "周六晚上七点，社区小剧场举办故事分享会，听众从院子北门入场。")
COPY = ("蓝线沿旧铁路向东走，经过两处观景台，终点是白塔下的公共花园。",
        "绿线从水车旁出发，绕过柳林和石桥，到达河边有长椅的休息处。",
        "橙线串起老街两侧的手作小铺，终点旁的志愿者可以帮忙盖纪念章。")
JOBS = (
    ("给周末公告栏排版。下面三条活动请按开始时间从早到晚排序。逐条照录完整原句，每条一行，只发排好的三条，不加标题和序号。\n"
     + "\n".join((NEWS[2], NEWS[0], NEWS[1])), "\n".join(NEWS)),
    ("校对散步地图，下面每行开头是审批状态。请按原顺序摘出所有已通过的正文，去掉状态标签，原句一字不改，每条一行，不加标题或说明。\n"
     + "【通过】" + COPY[0] + "\n【待定】红线绕行河口，桥边设有路标。\n【通过】"
     + COPY[1] + "\n【通过】" + COPY[2], "\n".join(COPY)),
)


def _plan(n):
    def assignment(key, version=1, *, mine=True, joint=False, signed=False, urgent=False, needs=()):
        owners = [ME, PEER] if joint else [ME] if mine else [PEER]
        row = dict(version=version, text=TITLE[key], participants=owners,
                   copies=[] if mine else [ME], completed_by=[ME] if signed else [],
                   requires=[["clear", k] for k in needs], due=90_000 if urgent else 3_600_000)
        return "duty", key, row

    def clearance(key, ready=False):
        return "clear", key, dict(version=2 if ready else 1, state="done" if ready else "open")

    def personal(seq, text):
        return PORT, seq, text

    both = ("picture", "captions")
    return [
        ("deck", "count", "deck", dict(version=1, value=194)),
        ("lawn", "count", "lawn", dict(version=1, value=162)),
        ("base", *assignment("base")),
        *(("job" + str(i+1), *personal(i+1, "问 " + JOBS[i][0])) for i in range(n)),
        ("narrow", *personal(n+1, "电影正在放映，分派给我的待办只提醒急事，普通的先别打扰我。")),
        ("quiet", *assignment("quiet")),
        ("informed", *assignment("late", mine=False)),
        ("signed", *assignment("signed", joint=True, signed=True, urgent=True)),
        ("picture", *clearance("picture")),
        ("captions", *clearance("captions")),
        ("interview", *clearance("interview")),
        ("held", *assignment("held", urgent=True, needs=("interview",))),
        ("other", *assignment("cue", mine=False, urgent=True, needs=both)),
        ("delegate", *assignment("cue", 2, urgent=True, needs=both)),
        ("partial", *clearance("picture", True)),
        ("update", "count", "lawn", dict(version=2, value=238)),
        ("query", *personal(n+2, "草坪区入场人数是多少？")),
        ("ready", *clearance("captions", True)),
        ("repeat", *assignment("cue", 2, urgent=True, needs=both)),
        ("handoff", *assignment("quiet", 2, mine=False)),
        ("restore", *personal(n+3, "恢复全部事项提醒")),
        ("late", *assignment("late", 2)),
    ]


def _plain(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    return str(value)


def run(provider, slots):
    """Execute one session with the supplied streaming provider. Return JSON-safe evidence."""
    if type(slots) is not int or slots not in (1, 2):
        raise ValueError("expected one or two seats")
    from eventlab.hub import EventHub, Feed, Watch
    from eventlab.questions import QuestionJob
    from eventlab.topics import FocusOwner, FocusSession

    start = perf_counter_ns()

    def us():
        return (perf_counter_ns() - start) // 1000

    journal, scoped, facts = Condition(), local(), RLock()
    finished = Event()
    rows = {s: {} for s in ("count", "duty", "clear")}
    writes, calls, sent, errors = [], [], [], []
    data = dict(slots=slots, receipts=writes, sent=sent, calls=calls, errors=errors,
                armed=False, stream=True, ingress={}, limit_us=LIMIT_US, lead_ms=120_000,
                person=ME, readings=READINGS, expected=[j[1] for j in JOBS[:slots]])

    def permit(source, who, key, version, purpose):
        with facts:
            return (who == ME and source in rows and key in rows[source]
                    and rows[source][key]["version"] == version
                    and purpose in ("read", "status", "push", "invalidate"))

    def feed(source):
        def current(key):
            with facts:
                return rows[source].get(key)

        def allow(who, key, version, purpose):
            return permit(source, who, key, version, purpose)

        if source == "clear":
            return Feed(current, allow, columns={"version": "version", "state": "state"})
        if source == "duty":
            fields = ("version", "text", "participants", "completed_by", "copies", "requires", "due")
            return Feed(current, allow, columns={x: x for x in fields})
        return Feed(current, allow)

    @contextmanager
    def gate(request):
        with facts:
            purposes = sorted(request.purposes)
            ok = bool(purposes) and all(permit(request.source, request.person, request.key,
                                              request.version, p) for p in purposes)
            scoped.access = dict(source=request.source, key=request.key, version=request.version,
                                 person=request.person, checks=purposes, at_us=us(), ok=ok)
            try:
                yield ok
            finally:
                scoped.access = None

    def receive(note):
        line = dict(start_us=us(), kind=note.kind, origin=note.origin, text=note.text,
                    label=getattr(note, "label", None), ref=getattr(note, "reference", None),
                    answer_to=getattr(note, "answer_to", None), access=getattr(scoped, "access", None))
        with journal:
            writes.append(line)
            line["ack_us"] = us()
            journal.notify_all()
        return True

    def model(job):
        e = job.events[0] if type(job) is QuestionJob and len(job.events) == 1 else None
        with journal:
            if (e is None or e.key != owner.key or e.seq not in range(1, slots+1)
                    or e.value != JOBS[e.seq-1][0] or any(c["seq"] == e.seq for c in calls)):
                errors.append(["unexpected_job", type(job).__name__])
                raise ValueError("unexpected job")
            c = dict(seq=e.seq, prompt=e.value, start_us=us(), usage=None, pieces=[], fragments=[])
            calls.append(c)

        def observe(text):
            with journal:
                now = us()
                c["fragments"].append(dict(at_us=now, text=text))
                if text.strip():
                    c["pieces"].append(now)
                    if len(c["pieces"]) == 1:
                        journal.notify_all()

        try:
            reply = provider(job, on_content=observe)
            with journal:
                c.update(end_us=us(), usage=reply.usage, finish=reply.finish_reason,
                         raw=getattr(reply, "text", getattr(reply, "content", None)))
            return reply
        except Exception as exc:
            with journal:
                c.update(end_us=us(), usage=getattr(exc, "usage", None), error=type(exc).__name__)
                errors.append(["provider", e.seq, type(exc).__name__])
            raise
        finally:
            with journal:
                c["streamed"] = "".join(f["text"] for f in c["fragments"])
                journal.notify_all()

    hub = EventHub(ME, {s: feed(s) for s in rows}, lead_ms=data["lead_ms"], device_watches=("count",),
                   watches={"count": Watch(">", 300, "入场人数（人）")})
    owner = FocusOwner(hub, PORT)
    app = FocusSession(hub, slots=slots, receiver=receive, on_chat_limit="report",
                       status_sources=("count",), readings=READINGS, topic_gate=gate, urgent_on_ready=True)

    def consume():
        try:
            app.run(model, max_calls=slots)
        except Exception as exc:
            with journal:
                errors.append(["session", type(exc).__name__])
        finally:
            with journal:
                finished.set()
                journal.notify_all()

    def wait_for(test, seconds):
        with journal:
            journal.wait_for(lambda: finished.is_set() or test(), timeout=seconds)

    consumer = Thread(target=consume, daemon=True)
    try:
        for name, source, key, body in _plan(slots):
            if name == "job1":
                consumer.start()
                wait_for(lambda: any(w["kind"] == "push" and TITLE["base"] in w["text"] for w in writes), .6)
            if name == "narrow":
                def streaming():
                    return len(calls) == slots and all(c["pieces"] and "end_us" not in c for c in calls)
                wait_for(lambda: streaming() or any("end_us" in c for c in calls), 30)
                with journal:
                    data.update(armed=streaming(), anchor_us=us())
            if name == "ready":
                # Keep the partially cleared state observable beyond the 100 ms bound.
                finished.wait(max(0, (observe_until - us()) / 1_000_000))
            x = dict(name=name, source=source, key=key, data=body, offer_us=us())
            sent.append(x)
            try:
                if source == PORT:
                    owner.submit(key, body)
                else:
                    with facts:
                        rows[source][key] = body
                    x["results"] = [[r.status, r.issue] for r in hub.port(source).notify(key)]
            except Exception as exc:
                errors.append([name, type(exc).__name__])
            finally:
                x["end_us"] = us()
            if name in ("narrow", "restore", "query"):
                wait_for(lambda: any(tuple(w["origin"] or ()) == (PORT, key)
                                     and w["kind"] in ("answer", "notice") for w in writes), .15)
            if name == "partial":
                observe_until = us() + 125_000
            if name in ("ready", "late"):
                text = TITLE["cue" if name == "ready" else "late"]
                wait_for(lambda: any(w["kind"] == "push" and text in w["text"] for w in writes), .35)
    finally:
        data["closing_us"] = us()
        hub.close()
    consumer.join(max(0, 65 - us() / 1_000_000))
    if consumer.is_alive():
        errors.append(["session", "timeout"])
    else:
        data["ingress"] = hub.status()
    with journal:
        data["end_us"] = us()
        snapshot = json.loads(json.dumps(data, ensure_ascii=False, default=_plain))
    snapshot["checks"] = audit(snapshot)
    return snapshot


def audit(data):
    """Use the frozen inputs, provider observations and receiver journal only."""
    n, writes = data["slots"], data["receipts"]
    calls = sorted(data["calls"], key=lambda c: c["seq"])
    sent = {x["name"]: x for x in data["sent"]}
    protocol = _plan(n)

    def clean(text):
        return "".join(text.split()) if isinstance(text, str) else ""

    def one(items):
        return items[0] if len(items) == 1 else None

    def personal(seq):
        return [w for w in writes if tuple(w["origin"] or ()) == (PORT, seq)
                and w["kind"] in ("answer", "notice")]

    def appears(key):
        return [i for i, w in enumerate(writes) if TITLE[key] in w["text"]]

    bad = [x["name"] for x in data["sent"] if x["source"] != PORT and
           (not x.get("results") or any(s == "unresolved" or issue for s, issue in x["results"]))]
    plan_ok = ([(x["name"], x["source"], x["key"], x["data"]) for x in data["sent"]] == protocol
               and data["person"] == ME and data["lead_ms"] == 120_000
               and [tuple(r) for r in data["readings"]] == list(READINGS)
               and all(0 <= x["offer_us"] <= x["end_us"] <= data["closing_us"] for x in data["sent"])
               and all(x["end_us"] <= y["offer_us"] for x, y in zip(data["sent"], data["sent"][1:]))
               and all(0 <= w["start_us"] <= w["ack_us"] <= data["end_us"] for w in writes))
    intake = bool(plan_ok and not data["errors"] and not bad and data["ingress"].get("complete"))
    seat_ids = [c["seq"] for c in calls] == list(range(1, n+1))
    pieces = [[f["at_us"] for f in c["fragments"] if f["text"].strip()] for c in calls]
    observed = bool(seat_ids and all(
        len(ts) >= 2 and ts == sorted(ts) == c["pieces"] and
        c["start_us"] <= ts[0] < ts[-1] <= c.get("end_us", -1)
        for c, ts in zip(calls, pieces)))
    start = max(ts[0] for ts in pieces) if observed else None
    end = min(ts[-1] for ts in pieces) if observed else None

    def adjacent(t):
        if t is None:
            return []
        out = []
        for c, ts in zip(calls, pieces):
            i, j = bisect_left(ts, t), bisect_right(ts, t)
            out.append([c["seq"], ts[i-1] if i else None, ts[j] if j < len(ts) else None])
        return out

    def timing(name, w):
        offer = sent.get(name, {}).get("offer_us")
        ack = w["ack_us"] if w else None
        ordered = bool(w and offer is not None and offer <= w["start_us"] <= ack)
        lag = ack-offer if ack is not None and offer is not None else None
        full = bool(ordered and observed and start < offer <= ack < end)
        return dict(offer_us=offer, ack_us=ack, lag_us=lag, ordered=ordered,
                    timely=ordered and lag <= LIMIT_US, full_fragments=full,
                    full_api=bool(ordered and seat_ids and
                                  all(c["start_us"] < offer <= ack < c.get("end_us", -1) for c in calls)),
                    at_offer=adjacent(offer), at_ack=adjacent(ack))

    def within(t):
        return t["timely"] and t["full_fragments"]

    def before(t, next_input):
        return bool(t["ordered"] and next_input in sent and t["ack_us"] <= sent[next_input]["offer_us"])

    def assignment(name, key):
        indices = appears(key)
        hits = [writes[i] for i in indices if writes[i]["kind"] == "push"]
        t = timing(name, one(hits))
        t.update(count=len(hits), indices=indices, correct=len(indices) == 1 and t["ordered"])
        return t

    base = assignment("base", "base")
    baseline = base["correct"] and before(base, "job1")
    urgent = assignment("ready", "cue")
    for step in ("other", "delegate"):
        urgent["from_"+step+"_us"] = (urgent["ack_us"] - sent[step]["offer_us"]
                                     if step in sent and urgent["ack_us"] is not None else None)
    partial_us = (sent["ready"]["offer_us"] - sent["partial"]["end_us"]
                  if {"ready", "partial"} <= set(sent) else None)
    urgent["busy_ok"] = bool(urgent["correct"] and within(urgent) and partial_us is not None
                             and partial_us >= 120_000)
    late = assignment("late", "late")
    late["busy_ok"] = late["correct"] and late["full_fragments"]
    noise = {k: appears(k) for k in ("quiet", "signed", "held")}
    pushes = [i for i, w in enumerate(writes) if w["kind"] == "push"]
    extra = [i for i in pushes if not any(TITLE[k] in writes[i]["text"] for k in ("base", "cue", "late"))]
    silent = bool(intake and not any(noise.values()) and not extra and partial_us is not None
                  and partial_us >= 120_000)

    def policy(name, seq, subsequent):
        candidates = personal(seq)
        w = one(candidates)
        t = timing(name, w)
        body = clean(w["text"]) if w else ""
        rejected = re.search(r"请选|请选择|请确认|是否|选项|菜单|确认后|未修改|未更改|未设置|没有修改|失败|无法|不支持|[?？]", body)
        scope = (("急" in body and any(s in body for s in ("只", "仅", "限于")))
                 if name == "narrow" else any(s in body for s in ("全部", "所有", "恢复正常", "不限")))
        accepted = bool(w and body != clean(sent.get(name, {}).get("data")) and scope and not rejected)
        t.update(kinds=[x["kind"] for x in candidates], explicit=accepted, before_inputs=before(t, subsequent))
        t["busy_ok"] = accepted and t["before_inputs"] and within(t)
        return t

    narrow = policy("narrow", n+1, "quiet")
    restore = policy("restore", n+3, "late")
    narrow["behavior"] = bool(baseline and silent and urgent["correct"] and before(urgent, "restore"))
    restore["behavior"] = bool(narrow["behavior"] and late["correct"])

    q = one([w for w in personal(n+2) if w["kind"] == "answer"])
    reading = timing("query", q)
    a = q and q["access"]
    reading["authorized"] = bool(a and a["ok"] and reading["ordered"]
                                 and (a["person"], a["source"], a["key"], a["version"]) == (ME, "count", "lawn", 2)
                                 and {"read", "status"} <= set(a["checks"])
                                 and reading["offer_us"] <= a["at_us"] <= q["start_us"])
    body = clean(q["text"]) if q else ""
    reading["correct"] = bool(reading["authorized"] and "草坪区" in body and "入场人数" in body
                              and re.search(r"最近上报[为是：:]?238(?!\d)", body)
                              and not any(token in body for token in ("看台区", "M1", "已达到告警"))
                              and sum("238" in w["text"] for w in writes) == 1
                              and not any(re.search(r"162|194", w["text"]) for w in writes))
    reading["busy_ok"] = reading["correct"] and within(reading)

    answers = []
    for seq in range(1, n+1):
        c = one([c for c in calls if c["seq"] == seq])
        outputs = [w for w in personal(seq) if w["kind"] == "answer"]
        w = one(outputs)
        prompt, target = JOBS[seq-1]
        stream = "".join(f["text"] for f in c["fragments"]) if c else ""
        stream_ok = bool(c and c.get("streamed") == stream and clean(stream) == clean(target))
        raw = c and c.get("raw")
        exact = bool(c and c.get("finish") == "stop" and c["prompt"] == prompt and stream_ok
                     and (raw is None or clean(raw) == clean(target)))
        delivered = bool(w and c and "end_us" in c and c["end_us"] <= w["start_us"]
                         and clean(w["text"]) == clean(target))
        usage = c and c.get("usage")
        known = bool(isinstance(usage, (list, tuple)) and len(usage) == 2
                     and all(type(v) is int and v > 0 for v in usage))
        answers.append(dict(seq=seq, model_exact=exact, stream_exact=stream_ok, usage_known=known,
                            raw_available=raw is not None, delivered_exact=delivered,
                            delivered_count=len(outputs), receipt=timing("job"+str(seq), w)))
    unexpected = [i for i, w in enumerate(writes) if w["kind"] == "failure"
                  or (w["kind"] == "answer" and tuple(w["origin"] or ()) not in
                      {(PORT, k) for k in range(1, n+4)})]
    busy = bool(intake and data["armed"] and baseline and silent and len(pushes) == 3
                and restore["behavior"] and all(t["busy_ok"] for t in (narrow, urgent, reading, restore, late)))
    continued = all(a["model_exact"] and a["delivered_exact"] for a in answers)
    return dict(intake=intake, plan_ok=plan_ok, bad_sources=bad, observed=observed,
                common_bounds_us=[start, end], common_us=max(0, end-start) if observed else None,
                baseline=baseline, base=base, narrow=narrow, partial_us=partial_us, urgent=urgent,
                query=reading, restore=restore, late=late, quiet=silent, noise_indices=noise,
                push_indices=pushes, extra_push_indices=extra, unexpected_indices=unexpected,
                busy=busy, answers=answers, continued=continued,
                complete=bool(busy and continued and not unexpected and all(a["usage_known"] for a in answers)))
