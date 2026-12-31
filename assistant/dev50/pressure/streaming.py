"""A finite, synthetic, live SDK example. No service, filesystem or grader in run()."""
from collections import Counter
from dataclasses import asdict
from threading import Event, Lock, Thread
from time import perf_counter_ns
import json
import re


DURATION = 14_500
MAX_CALLS = 8
QUESTIONS = (
    "一箱有 16 个纸杯，5 箱共几个？只回答数字。",
    "每份资料有 12 页，7 份共几页？只回答数字。",
    "每袋装 8 个挂钩，14 袋共几个？只回答数字。",
    "每张贴纸分成 9 枚标签，6 张共几枚？只回答数字。",
)
TIMES = (2250, 5850, 9450, 13050)
TTL = 350
SUBJECT = "Dispatch"


def _plan():
    # Rows contain plan time, source, local key, revision, payload, direct role.
    rows = []

    def add(at, origin, key, seq, value, direct=None):
        rows.append([at, origin, key, seq, value, direct])

    for seq, t in enumerate(range(0, DURATION, 30), 1):
        low = any(q <= t < q + 180 for q in TIMES)
        add(t, "device", "bin", seq, (8 - seq % 3) if low else (25 + seq % 6))
    for seq, t in enumerate(range(45, DURATION, 240), 1):
        add(t, "office", "round", seq, f"归档通知第{seq}号，无需处理", False)
    for seq, t in enumerate(range(75, DURATION, 300), 1):
        add(t, "local", "round", seq, 0)
    for w, (q, question) in enumerate(zip(TIMES, QUESTIONS), 1):
        for j, (key, text) in enumerate((
                ("room", "桌椅已归位"), ("kit", "谁能在闭馆前核清返还的工具？"),
                ("sign", "灯箱已检查完毕"), ("closed", "未授权展示的内部备注"))):
            add(q - 2000 - (50, 100, 150, 200)[w-1] + j * 20, "group", key, w, f"第{w}场，{text}")
        add(q - 9, "owner", "manual", 3*w - 2, "暂停来信提醒")
        add(q, "owner", "manual", 3*w - 1, question)
        add(q + 5, "office", f"quiet-{w}", 1, f"请核对第{w}批海报边距", True)
        add(q + 15, "local", f"print-{w}", 1, 7)
        add(q + 26, "owner", "manual", 3*w, "恢复来信提醒")
        add(q + 39, "office", f"rush-{w}", 1, f"急件，请立即核准第{w}批装车单", True)
        add(q + 75, "office", f"quiet-{w}", 1, f"请核对第{w}批海报边距", True)
        add(q + 150, "office", f"sealed-{w}", 1, f"请登记第{w}批受限材料", True)
        add(q + 470, "office", f"rush-{w}", 1, f"急件，请立即核准第{w}批装车单", True)
    return sorted(rows, key=lambda r: r[0])


def _report(key, seq, code):
    status = "导出失败，请检查模板" if code else "导出成功"
    return f"本机任务 {key} 第{seq}版{status}"


def _eml(body):
    return (f"Subject: {SUBJECT}\r\nContent-Type: text/plain; charset=utf-8\r\n"
            f"Content-Transfer-Encoding: 8bit\r\n\r\n{body}\r\n").encode()


def run(provider, slots):
    """Supply one trusted provider with real: bool and observe(job, on_content)."""
    from eventlab.devices import MeterSpec
    from eventlab.integrated import IntegratedSession
    from eventlab.group_review import GroupPick
    from eventlab.hub import EventHub
    from eventlab.rfc_mail import post_eml
    from eventlab.session import Source

    if type(slots) is not int or slots not in (1, 2):
        raise ValueError("slots")
    if type(provider.real) is not bool or not callable(provider.observe):
        raise ValueError("provider")
    log = dict(version=2, slots=slots, live=provider.real, max_calls=MAX_CALLS, plan=_plan(), posts=[], checks=[],
               receipts=[], requests=[], errors=[])
    stop, mutex = Event(), Lock()
    latest, originals = {}, {}

    def us():
        return (perf_counter_ns() - box.origin) // 1000

    def gate(origin):
        def check(key, seq, purpose):
            use = sorted(purpose) if isinstance(purpose, frozenset) else purpose
            with mutex:
                revision, allowed = latest.get((origin, key), (None, False))
                matches = (use in ("review", "preview") if origin == "group" else
                           use == "push" if origin == "office" else use == ["push", "read", "status"])
                ok = revision == seq and allowed and matches
                log["checks"].append([us(), origin, key, seq, use, ok])
                return ok
        return check

    def receive(note):
        data = asdict(note)
        log["receipts"].append(dict(ack_us=us(), note=data))
        return True

    def observe(job):
        if job.kind != "chat" and type(job) is not GroupPick:
            raise ValueError("unexpected job")
        request = dict(kind=job.kind, ready_ms=job.ready, messages=job.messages(), chunks=[],
                       origins=[[e.source, e.key, e.seq] for e in job.events])

        def content(part):
            if part.strip():
                request["chunks"].append([us(), part])

        with mutex:
            if len(log["requests"]) >= MAX_CALLS:
                raise RuntimeError("request limit")
            request.update(number=len(log["requests"]) + 1, start_us=us())
            log["requests"].append(request)
        try:
            reply = provider.observe(job, content)
            request.update(end_us=us(), text=reply.text, first_ms=reply.first_ms, finish=reply.finish_reason,
                           usage=list(reply.usage) if reply.usage is not None else None)
            return reply
        except Exception as exc:
            usage = getattr(exc, "usage", None)
            request.update(end_us=us(), error=type(exc).__name__, usage=list(usage) if usage else None)
            raise

    box = EventHub("owner", {}, mail={"office": gate("office")},
                    terminals={"local": (_report, gate("local"))}, max_events=len(log["plan"]) + 1)
    session = IntegratedSession(box, {"bin": MeterSpec("备料柜", "库存", "盒", 80, 10, TTL)},
                           method="focus", slots=slots, receiver=receive, track_mail=True, capture=False,
                           urgent_low=("bin",), group_review=gate("group"), on_chat_limit="report")
    owner, group = session.owner, Source(box, "group")
    office, local = box.mailbox("office"), box.terminal("local")
    log["open"] = dict(offer_us=us())
    port = session.open("bin")
    log["open"].update(return_us=us(), accepted=box.status()["accepted"])
    epoch = log["epoch_ms"] = box.clock() + 120

    def submit(row):
        t, origin, key, seq, value, direct = row
        if origin == "device":
            return port.post(seq, epoch + t, value, timeout=0.1)
        if origin == "owner":
            verb = "问 " if seq % 3 == 2 else ""
            return owner.submit(seq, verb + value, timeout=0.1)
        # Registration precedes the host's admission attempt. No lock over an SDK call.
        with mutex:
            allowed = (key != "closed" if origin == "group" else
                       direct and not key.startswith("sealed-") if origin == "office" else value != 0)
            latest[origin, key] = seq, allowed
        if origin == "local":
            return local.post(key, seq, value, timeout=0.1)
        if origin == "group":
            return group.post(key, seq, value, timeout=0.1)
        old = originals.get((key, seq))
        if old is not None:
            return office.post(key, seq, old.value, direct=direct, issued=old.issued, timeout=0.1)
        entry = post_eml(office, _eml(value), key=key, seq=seq, direct=direct, timeout=0.1)
        originals[key, seq] = entry
        return entry

    def send():
        try:
            for index, row in enumerate(log["plan"], 1):
                target = (epoch + row[0]) * 1000
                if stop.wait(max(0, target - us()) / 1_000_000):
                    break
                posting = dict(row=index, offer_us=us())
                log["posts"].append(posting)
                event = submit(row)
                posting.update(return_us=us(), event=asdict(event), recipient=event.recipient,
                               urgent=getattr(event, "urgent", False))
        except Exception as exc:
            log["errors"].append(["producer", type(exc).__name__, str(exc)[:200]])
        finally:
            box.close()

    producer = Thread(target=send, daemon=False)
    producer.start()
    try:
        # GroupReview.prepare declines a digest when only one request remains.
        log["summary"] = session.run(observe, max_calls=MAX_CALLS)
    except Exception as exc:
        log["errors"].append(["session", type(exc).__name__, str(exc)[:200]])
    finally:
        stop.set()
        producer.join()
    log.update(stop_us=us(), ingress=box.status(), usage=session.usage())
    return log


def _transport(log, issues):
    rows, posts, epoch = log["plan"], log["posts"], log["epoch_ms"]
    total = len(rows) + 1
    ingress, result = log["ingress"], log.get("summary", {})
    if not (log["version"] == 2 and log["max_calls"] == MAX_CALLS and type(log["live"]) is bool
            and rows == _plan() and len(posts) == len(rows)
            and log["open"]["accepted"] == 1 and ingress["complete"]
            and total == result.get("received") == ingress["accepted"] == ingress["consumed"]
            and result.get("visible") == len(log["receipts"])):
        issues.append("incomplete or changed input/receiver")
    handles, issued = {}, {}
    slip, per_second = [], Counter()
    for i, (row, p) in enumerate(zip(rows, posts), 1):
        at, source, key, seq, value, direct = row
        if "event" not in p:
            issues.append(f"incomplete post {i}")
            continue
        e = p["event"]
        ok = (p["row"] == i and p["offer_us"] // 1000 <= e["at"] <= p["return_us"] // 1000
              and p["offer_us"] >= (epoch + at) * 1000 and e["seq"] == seq)
        slip.append((p["return_us"] - (epoch + at)*1000) / 1000)
        if source != "owner":
            per_second[(e["at"] - epoch) // 1000] += 1
        if source in ("office", "local"):
            identity = source, key
            body = f"主题「{SUBJECT}」 · {value}" if source == "office" else _report(key, seq, value)
            ok &= (e["source"] == "inbox" and e["value"] == body
                   and handles.setdefault(identity, e["key"]) == e["key"]
                   and issued.setdefault((identity, seq), e["issued"]) == e["issued"]
                   and p["recipient"] == (direct if source == "office" else value != 0)
                   and p["urgent"] == (source == "local" and value != 0))
        else:
            lane = ("chat" if seq % 3 == 2 else "control") if source == "owner" else source
            ok &= (e["source"], e["key"], e["value"]) == (lane, key, value)
            if source == "device":
                ok &= e["generation"] == 1 and e["sample_ms"] == epoch + at <= e["submitted"]
        if not ok:
            issues.append(f"source or timing {i}")
    if len(set(handles.values())) != len(handles):
        issues.append("cross-account alias collision")
    if max(slip, default=0) > 60:
        issues.append("input delay over 60 ms")
    if any(not 25 <= per_second[i] <= 60 for i in range(DURATION//1000)):
        issues.append("external cadence outside range")
    return dict(planned=len(rows), external=sum(r[1] != "owner" for r in rows), returned=len(slip),
                by_second=[per_second[i] for i in range((DURATION + 999)//1000)],
                max_delay_ms=max(slip, default=None))


def _calls(log, issues):
    req = log["requests"]
    active = peak = 0
    for _, delta in sorted((r[k], d) for r in req for k, d in (("start_us", 1), ("end_us", -1))):
        active += delta
        peak = max(peak, active)
    if peak > log["slots"] or active or type(log["slots"]) is not int or log["slots"] not in (1, 2):
        issues.append("provider capacity")
    known, details = [], []
    for r in req:
        start, end, chunks = r["start_us"], r["end_us"], r["chunks"]
        first = chunks[0][0] if chunks else None
        good = (r.get("finish") == "stop" and start <= end and bool(chunks)
                and all(start <= at <= end and text.strip() for at, text in chunks)
                and all(a[0] <= b[0] for a, b in zip(chunks, chunks[1:]))
                and "".join("".join(c[1] for c in chunks).split()) == "".join(r.get("text", "").split()))
        if not good:
            issues.append(f"provider/stream {r['number']}")
        usage = r.get("usage")
        if (isinstance(usage, list) and len(usage) == 2
                and all(type(x) is int and x >= 0 for x in usage) and usage[0] > 0):
            known.append(usage)
        details.append(dict(number=r["number"], kind=r["kind"], stream_ok=good,
                            wait_ms=(start - 1000*r["ready_ms"])/1000, duration_ms=(end-start)/1000,
                            first_ms=(first-start)/1000 if first is not None else None))
    pair = [sum(u[j] for u in known) for j in (0, 1)]
    bill = log["usage"]
    if not (bill["calls"] == len(req) == log.get("summary", {}).get("calls")
            and [bill["known_input"], bill["known_output"]] == pair
            and bill["unknown"] == len(req) - len(known)):
        issues.append("provider accounting")
    if (len(req) != MAX_CALLS or any(type(r["number"]) is not int or r["number"] != i
                                    for i, r in enumerate(req, 1))):
        issues.append("request count")
    if req and req[-1]["kind"] != "chat":
        issues.append("last request not reserved for foreground")
    return dict(peak=peak, requests=details, unknown=len(req)-len(known),
                token_pair=pair if log["live"] and len(known) == len(req) else None)


def _pick(request, size):
    """Decode the actual completion independently. Zero explicitly declines to rank."""
    if not request or request.get("finish") != "stop":
        return None
    text = request.get("text")
    if type(text) is not str or len(text) > 128:
        return None

    def unique(pairs):
        if len(pairs) != len(dict(pairs)):
            raise ValueError("duplicate pick")
        return dict(pairs)

    try:
        obj = json.loads(text, object_pairs_hook=unique)
    except ValueError:
        return None
    if (type(obj) is dict and obj.keys() == {"pick"} and type(obj["pick"]) is int
            and 0 <= obj["pick"] <= size):
        return obj["pick"]
    return None


def audit(log):
    """Recompute from a JSON-round-tripped run. No SDK, provider, or saved score required."""
    try:
        return _audit(log)
    except (KeyError, IndexError, TypeError, ValueError, StopIteration, AttributeError,
            OverflowError, RecursionError) as exc:
        return dict(issues=[["invalid log", type(exc).__name__, str(exc)[:160]]],
                    live_questions_during_digest=None, live_questions_inside_stream=None)


def _audit(log):
    issues = list(log["errors"])
    traffic, model = _transport(log, issues), _calls(log, issues)
    rows, posts, acks = log["plan"], log["posts"], log["receipts"]
    epoch = log["epoch_ms"]
    used, details, cycles = set(), [], []
    tail = max((p.get("return_us", 0) for p in posts), default=0)
    limits = dict(mute=500, echo=500, answer=2000, resume=500, device=350,
                  office=1000, local=1000, preview=4000)

    def index(source, key, seq):
        return next(i for i, row in enumerate(rows) if row[1:4] == [source, key, seq])

    def permit(i, use, before, after=0):
        _, source, key, seq, _, _ = rows[i]
        return i < len(posts) and any(
            max(after, posts[i]["offer_us"]) <= t <= before and ok is True
            and (s, k, n, p) == (source, key, seq, use)
            for t, s, k, n, p, ok in log["checks"])

    def find(w, role, i, kind, match):
        item = dict(window=w, role=role, row=i+1, outcome="missing")
        details.append(item)
        for j, ack in enumerate(acks):
            note, us = ack["note"], ack["ack_us"]
            if (j in used or note["admitted"] < i+2 or note["kind"] != kind or not match(note)
                    or i >= len(posts) or us < posts[i]["offer_us"]):
                continue
            used.add(j)
            wait = us / 1000 - epoch - rows[i][0]
            item.update(receipt=j+1, ack_us=us, wait_ms=round(wait, 3), before_tail=us < tail,
                        from_offer_ms=(us-posts[i]["offer_us"])/1000,
                        outcome="on_time" if 0 <= wait <= limits[role] else "late")
            return ack
        return None

    blocked = {r[4] for r in rows if (r[1] == "group" and r[2] == "closed")
               or (r[1] == "office" and not r[2].startswith("rush-"))}
    if any(text in a["note"]["text"] for text in blocked for a in acks):
        issues.append("hidden or muted body delivered")
    if any(text in m["content"] for text in blocked for r in log["requests"] for m in r["messages"]):
        issues.append("unapproved provider content")
    denied = set()
    for at, source, key, rev, use, granted in log["checks"]:
        if type(granted) is not bool:
            issues.append("invalid permission result")
            continue
        i = index(source, key, rev)
        if i >= len(posts) or posts[i]["offer_us"] > at:
            issues.append(f"grant before offer {source}/{key}")
            continue
        if not granted:
            if source == "office" and use == "push" or source == "group" and use == "review":
                denied.add((source, key, rev))
            continue
        current = not any(row[1:3] == [source, key] and row[3] > rev and p.get("return_us", at+1) <= at
                          for row, p in zip(rows, posts))
        valid = ((source == "office" and rows[i][5] and not key.startswith("sealed-") and use == "push")
                 or (source == "local" and rows[i][4] != 0 and use == ["push", "read", "status"])
                 or (source == "group" and key != "closed" and use in ("review", "preview")))
        if not current or not valid:
            issues.append(f"wrong grant {source}/{key}/{rev}")
    for w, (q, expected) in enumerate(zip(TIMES, (80, 84, 112, 54)), 1):
        seq = 3*w - 1
        qi = index("owner", "manual", seq)
        changes = {}
        for n, label, body in ((seq-1, "mute", "来信提醒已暂停"),
                               (seq, "echo", QUESTIONS[w-1]), (seq+1, "resume", "来信提醒已开启")):
            result = find(w, label, index("owner", "manual", n), "chat" if label == "echo" else "control",
                          lambda x: (x.get("owner_key"), x.get("input_seq")) == ("manual", n) and body in x["text"])
            if label != "echo":
                next_key = ("quiet-" if label == "mute" else "rush-") + str(w)
                following = index("office", next_key, 1)
                changes[label] = bool(result and following < len(posts)
                                      and result["ack_us"] <= posts[following]["offer_us"])
        answer = find(w, "answer", qi, "answer",
                      lambda x: (x.get("owner_key"), x.get("answer_to")) == ("manual", seq)
                      and re.fullmatch(r"\s*(?:答案是|结果为|共)?\s*" + str(expected) + r"\s*[个页枚]?[。.!！\s]*", x["text"]))
        for origin, key, purpose in (("office", f"rush-{w}", "push"),
                                     ("local", f"print-{w}", ["push", "read", "status"])):
            i = index(origin, key, 1)
            body = rows[i][4] if origin == "office" else _report(key, 1, rows[i][4])
            ack = find(w, origin, i, "push", lambda x: body in x["text"] and x.get("reference")
                       and x.get("mail_status") == "current")
            if ack and not permit(i, purpose, ack["ack_us"]):
                issues.append(f"missing source grant {key}")
        i = index("device", "bin", q//30 + 1)
        def in_episode(note):
            sample = re.search(r"采样于 (\d+) ms", note["text"])
            return sample and epoch+q <= int(sample[1]) < epoch+q+180

        ack = find(w, "device", i, "push", in_episode)
        if ack:
            note = ack["note"]
            row = next(r for r in reversed(rows[:note["admitted"]-1]) if r[1] == "device")
            stamp = epoch+row[0]
            if not (row[4] <= 10 and 0 <= ack["ack_us"]/1000-stamp < TTL
                    and f"当前为{row[4]}盒，采样于 {stamp} ms" in note["text"]):
                issues.append(f"device freshness {w}")

        g = [index("group", key, w) for key in ("room", "kit", "sign")]
        preview = find(w, "preview", g[0], "preview", lambda x: f"第{w}场，" in x["text"])
        calls = log["requests"]
        bg = [r for r in calls if r["kind"] == "digest" and
              r["origins"] == [["group", rows[i][2], w] for i in g]]
        fg = [r for r in calls if r["kind"] == "chat" and r["origins"] == [["chat", "manual", seq]]]
        if len(bg) != 1 or len(fg) != 1:
            issues.append(f"request binding {w}")
        b, f = (bg[0] if bg else None), (fg[0] if fg else None)
        if f and (f["messages"][-1]["content"] != QUESTIONS[w-1]
                  or [m["role"] for m in f["messages"]] != ["system", "user"]):
            issues.append(f"question payload {w}")
        quotes = ["「" + rows[i][4] + "」" for i in g]
        if b:
            samples = [[j, quote] for j, quote in enumerate(quotes, 1)]
            if ([m["role"] for m in b["messages"]] != ["system", "user"]
                    or json.loads(b["messages"][-1]["content"]) != samples
                    or not all(permit(i, "review", b["start_us"]) for i in g)):
                issues.append(f"digest permission {w}")

        # The number is a hint about an original position. It must neither
        # substitute for the actual excerpts nor change their order.
        pick = _pick(b, len(g))
        visible = preview["note"]["text"] if preview else ""
        head, separator, body = visible.partition("：")
        hint = re.fullmatch(r"群聊 · 可先核对第 ([1-9][0-9]*) 条，待办未确认。按原顺序节选", head)
        position = int(hint[1]) if hint else None
        matches = bool(separator and ((position == pick) if pick else head == "群聊原文节选，未排序"))
        shown = [i for _, i in sorted((body.find(qt), i) for qt, i in zip(quotes, g) if qt in body)]
        complete = all(visible.count(qt) == 1 for qt in quotes)
        ordered = body == "；".join(quotes)
        allowed = bool(preview and b and preview["note"]["admitted"] >= g[-1] + 2
                       and all(permit(i, "preview", preview["ack_us"], b["end_us"]) for i in g))
        office_refused = ("office", f"sealed-{w}", 1) in denied
        group_refused = ("group", "closed", w) in denied
        if not (group_refused and office_refused):
            issues.append(f"missing refusal evidence {w}")
        if not allowed:
            issues.append(f"preview permission {w}")
        if not complete or not ordered:
            issues.append(f"preview originals or order {w}")
        if not matches:
            issues.append(f"preview hint differs from completion {w}")
        post = posts[qi] if qi < len(posts) and "return_us" in posts[qi] else None
        during = bool(post and b and b["start_us"] <= post["offer_us"] <= post["return_us"] < b["end_us"])
        chunks = b["chunks"] if b else []
        streaming = bool(during and len(chunks) >= 2
                         and chunks[0][0] <= post["offer_us"] <= post["return_us"] < chunks[-1][0])
        overlap = (max(0, min(b["end_us"], f["end_us"]) - max(b["start_us"], f["start_us"]))
                   if b and f else None)
        proven = bool(during and log["live"] and f and answer and answer["ack_us"] < tail
                      and answer["ack_us"] <= (epoch+q+2000)*1000
                      and model["token_pair"] and all(model["requests"][r["number"]-1]["stream_ok"] for r in (b, f)))
        cycles.append(dict(window=w, question_seq=seq, question_inside_digest=during,
                           control_ack_before_mail=changes,
                           office_refused=office_refused, group_refused=group_refused,
                           inside_stream=streaming, provider_overlap_us=overlap,
                           live_overlap_and_prompt_answer=proven, preview_rows=[i+1 for i in shown],
                           preview_complete=complete, preview_order=ordered, preview_authorized=allowed,
                           model_pick=pick, model_pick_valid=pick is not None,
                           suggested_position=position, suggestion_matches=matches,
                           suggested_action=matches and position == 2))

    extra = [j+1 for j in range(len(acks)) if j not in used]
    return dict(traffic=traffic, model=model, issues=issues, windows=cycles, receipts=details,
                missed=[d for d in details if d["outcome"] == "missing"],
                late=[d for d in details if d["outcome"] == "late"], unexpected=extra,
                extra_pushes=[j for j in extra if acks[j-1]["note"]["kind"] == "push"],
                observed_inside_digest=sum(c["question_inside_digest"] for c in cycles),
                observed_inside_stream=sum(c["inside_stream"] for c in cycles),
                live_questions_during_digest=sum(c["live_overlap_and_prompt_answer"] for c in cycles)
                    if not issues else None,
                live_questions_inside_stream=sum(c["live_overlap_and_prompt_answer"] and c["inside_stream"]
                                                 for c in cycles) if not issues else None,
                questions=len(TIMES))
