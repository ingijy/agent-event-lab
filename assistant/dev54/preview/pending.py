"""A real owner turn on a stream's first nonempty reply chunk. Synthetic data only."""
from dataclasses import asdict
from time import perf_counter_ns, monotonic
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from eventlab.ingress import LiveInbox
from eventlab.owner import OwnerInput
from eventlab.session import Session, Source


ASK = "群聊预览先看「H82」"
BODY = "H82 取件时间提前到上午"
HIDDEN = "H82 内部计费调整"
URGENT = "@我 到站了，请去接驳口"


def trial(provider, slots, scenario):
    if slots not in (1, 2) or scenario not in ("before", "during", "forbidden"):
        raise ValueError("invalid setting")
    box = LiveInbox()
    feed, owner = Source(box, "group"), OwnerInput(box)
    start = perf_counter_ns()
    received, gates, receipts, requests = [], [], [], []
    asked = Event()
    shown = Event()

    def us():
        return (perf_counter_ns() - start) // 1000

    def gate(key, seq, purpose):
        allowed = key != "private" and (key != "main" or purpose == "preview" and scenario != "forbidden")
        gates.append([key, seq, purpose, allowed])
        return allowed

    def receive(note):
        receipts.append(dict(received_us=us(), **asdict(note)))
        if note.kind == "preview":
            shown.set()
        return True

    def change():
        record = dict(submitted_us=us())
        received.append(record)
        item = owner.post(1, ASK)
        record.update(accepted_ms=item.at, returned_us=us())
        feed.post("urgent", 1, URGENT)
        asked.set()

    def invoke(job):
        data = dict(kind=job.kind, messages=job.messages(), began_us=us(), chunks_us=[])
        requests.append(data)

        def observe(s):
            if s.strip():
                data["chunks_us"].append(us())
                if not asked.is_set():
                    change()
        try:
            reply = provider.observe(job, observe)
            data.update(answer=reply.text, usage=reply.usage, finish=reply.finish_reason)
            return reply
        finally:
            data["end_us"] = us()

    app = Session(box, window=400, slots=slots, group_review=gate, receiver=receive)
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(app.run, invoke, max_calls=2)
        try:
            feed.post("main", 1, BODY)
            feed.post("private", 1, HIDDEN)
            for i in range(12):
                feed.post(f"m{i}", 1, f"托运台进度 {i}")
            if scenario == "before":
                change()
            until = monotonic() + 10
            while not running.done() and monotonic() < until:
                if shown.wait(.05):
                    break
        finally:
            box.close()
        result = running.result(timeout=30)
    return dict(scenario=scenario, slots=slots, requests=requests, edits=received, gates=gates,
                receipts=receipts, accepted=result["received"], calls=result["calls"], input=box.status())


def score(row):
    requests, entries = row["requests"], row["edits"]
    notes = row["receipts"]
    at = entries[0]["submitted_us"] if entries else None
    def select(kind):
        return [m for m in notes if m["kind"] == kind]
    controls, previews, urgent = (select(k) for k in ("control", "preview", "push"))
    early = row["scenario"] == "before"
    def wait(msg):
        return msg[0]["received_us"] - at if len(msg) == 1 and at is not None else None
    def streamed(msg):
        if early or not requests or not requests[0]["chunks_us"]:
            return None
        r = requests[0]
        return bool(len(msg) == 1 and at is not None and
                    r["chunks_us"][0] <= at <= msg[0]["received_us"] < r["end_us"])
    denied = row["scenario"] == "forbidden"
    private = any(HIDDEN in m["text"] or (denied and BODY in m["text"]) for m in notes)
    visible = len(previews) == 1 and (BODY in previews[0]["text"]) != denied
    model_saw_private = any("H82" in str(r["messages"]) for r in requests)
    complete = (len(controls) == len(previews) == len(urgent) == len(entries) == 1
                and "为含「H82」" in controls[0]["text"] and URGENT in urgent[0]["text"]
                and visible and not private and not model_saw_private
                and len(requests) == row["calls"] == (0 if early else 1) and row["input"]["complete"])
    return dict(complete=complete, calls=len(requests), unknown=sum(r.get("usage") is None for r in requests),
                tokens=sum(sum(r["usage"]) for r in requests if r.get("usage")),
                private=private, model_saw_private=model_saw_private, urgent_count=len(urgent),
                controls=len(controls), previews=len(previews), ack_us=wait(controls), display_us=wait(previews),
                ack_during_stream=streamed(controls), preview_during_stream=streamed(previews),
                urgent_during_stream=streamed(urgent), urgent_us=wait(urgent))
