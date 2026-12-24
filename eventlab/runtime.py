"""One admission and delivery implementation, two clocks."""
import heapq
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import replace
from itertools import count

from .domain import State, VERIFY
from .model import Job, fake, selected

METHODS = ("fifo", "direct", "batch", "delta", "hybrid", "relay", "stable", "no_guard", "global_rev")


class Engine:
    def __init__(self, method="delta", slots=1, window=400):
        if method not in METHODS or slots not in (1, 2) or not 1 <= window <= 60000:
            raise ValueError("invalid scheduling parameters")
        self.method, self.slots, self.window = method, slots, window
        self.state = State(global_revision=method == "global_rev")
        self.pending, self.sequence = [], count()
        self.batch, self.candidates, self.flush_at = {}, {}, None
        self.digest_at = None
        self.inline = []
        self.probe_pending = None
        self.probe_due = None
        self.seen = set()
        self.out = dict(method=method, slots=slots, window=window, notifications=[], chats=[],
                        digests=[], calls=[], log=[], max_pending=0, dropped=0, invalid=0)

    def log(self, at, kind, text):
        self.out["log"].append([at, kind, text])

    def queue(self, job):
        priority = 0 if self.method == "fifo" else job.priority
        heapq.heappush(self.pending, (priority, next(self.sequence), job))
        self.out["max_pending"] = max(self.out["max_pending"], len(self.pending))

    def arrive(self, event):
        at = event.at
        card, reason = self.state.apply(event)
        self.log(at, event.source, reason + " · " + event.value)
        if not self.state.digest:
            self.digest_at = None
        elif self.digest_at is None:
            self.digest_at = at + 2000
        if event.source == "control":
            return
        if event.source == "chat":
            self.queue(Job("chat", at, (event,)))
        elif self.method in ("fifo", "direct"):
            self.queue(Job("event", at, (event,), (card,) if card else ()))
        elif self.method == "batch":
            if self.flush_at is None:
                self.flush_at = at + self.window
            self.batch[event.identity + (event.value,)] = event
            if card:
                self.candidates[card.key] = card
        elif card and self.method in ("relay", "stable") and event.source in {"organizer", "probe"}:
            if self.method == "stable" and event.source == "probe":
                self.probe_pending, self.probe_due = card, at + 250
            elif card.text != VERIFY:
                self.inline.append(card)
            else:
                self.queue(Job("event", at, (event,), (card,)))
        elif card and self.method in ("hybrid", "relay", "stable") and event.source in {"screen", "inbox"}:
            # Short bounded hold on sources likely to arrive together. Never reset the timer.
            if self.flush_at is None:
                self.flush_at = at + max(1, self.window // 2)
            self.batch[card.key] = event
            self.candidates[card.key] = card
        elif card:
            self.queue(Job("event", at, (event,), (card,)))

    def timer(self):
        deadlines = self.flush_at, self.digest_at, self.probe_due, self.state.expiry
        return min((x for x in deadlines if x is not None), default=None)

    def flush(self, at):
        self.state.expire(at)
        for card in self.inline:
            if self.state.current(card):
                self.publish(card, at, "rule")
        self.inline.clear()
        if not self.state.digest:
            self.digest_at = None
        if self.probe_due is not None and at >= self.probe_due:
            if not self.state.fresh_sample(at):
                self.log(at, "skip", "观察期缺少近期读数，探头状态未知")
            elif self.state.current(self.probe_pending):
                self.publish(self.probe_pending, at, "rule")
            else:
                self.log(at, "skip", "观察期内状态变化，撤下探头提醒")
            self.probe_pending, self.probe_due = None, None
        if self.flush_at is not None and at >= self.flush_at:
            active = tuple(c for c in self.candidates.values() if self.state.current(c))
            if self.method == "batch":
                self.queue(Job("event", at, tuple(self.batch.values()), active))
            elif active:
                self.queue(Job("event", at, tuple(self.batch[c.key] for c in active), active))
            self.batch, self.candidates, self.flush_at = {}, {}, None
        if self.digest_at is not None and at >= self.digest_at:
            items = self.state.digest
            self.state.digest = []
            self.digest_at = None
            if items:
                self.queue(Job("digest", at, tuple(items[-8:]), count=len(items), epoch=self.state.digest_epoch))

    def take(self, at):
        while self.pending:
            _, _, job = heapq.heappop(self.pending)
            if job.kind == "chat":
                job = replace(job, context=self.state.context(job.events[0].value, at))
            elif job.kind == "digest":
                if job.epoch != self.state.digest_epoch or "digest" not in self.state.allowed:
                    continue
            elif self.method in ("hybrid", "relay", "stable"):
                valid = [(e, c) for e, c in zip(job.events, job.cards) if self.state.current(c)]
                if not valid:
                    continue
                valid_events, valid_cards = zip(*valid)
                job = replace(job, events=valid_events, cards=valid_cards)
            elif self.method in ("delta", "global_rev", "no_guard"):
                if not self.state.current(job.cards[0]):
                    self.log(at, "skip", "入模前撤下 · " + job.cards[0].text)
                    continue
            return job
        return None

    def finish(self, job, start, end, reply):
        r = self.out
        r["calls"].append({
            "kind": job.kind, "ready": job.ready, "start": start, "end": end,
            "bytes": job.content_bytes(), "usage": reply.usage, "items": len(job.events),
        })
        if job.kind == "chat":
            first = None if reply.first_ms is None else start - job.ready + reply.first_ms
            question = job.events[0].value
            current = self.state.context(question, end)
            changed = current != job.context
            answer = ("生成期间状态有变化。最新记录：" + current) if changed else reply.text
            r["chats"].append({
                "at": job.ready, "wait": start - job.ready, "first": first,
                "done": end - job.ready, "question": question, "answer": answer,
                "substituted": changed, "at_start": job.context,
            })
            self.log(end, "answer", answer)
            return
        if job.kind == "digest":
            if job.epoch == self.state.digest_epoch and "digest" in self.state.allowed:
                r["digests"].append({"at": end, "size": job.count, "text": reply.text})
                self.log(end, "digest", reply.text)
            return
        try:
            cards = selected(reply.text, job.cards)
        except (TypeError, ValueError):
            r["invalid"] += 1
            self.log(end, "invalid", "模型选择无效，未发送")
            return
        for c in cards:
            if self.method != "no_guard" and not self.state.current(c):
                r["dropped"] += 1
                self.log(end, "drop", "发送前撤下 · " + c.text)
                continue
            self.publish(c, end, "review")

    def publish(self, card, at, route):
        if card.generation in self.seen:
            return
        self.seen.add(card.generation)
        display = card.text
        if card.key == "case" and not self.state.fresh_sample(at):
            display = f"{card.start} ms 时曾记录「{card.text}」，当前读数已过期。"
        self.out["notifications"].append(
            {"at": at, "key": card.key, "text": card.text, "display": display, "route": route}
        )
        self.log(at, "push", display)


def validate(events):
    if any(a.at > b.at for a, b in zip(events, events[1:])):
        raise ValueError("unsorted arrival stream")


def simulate(events, *, service=350, **options):
    """At ties, arrivals and rule changes precede completion and new admission."""
    validate(events)
    if not 1 <= service <= 60000:
        raise ValueError("service must be 1..60000 ms")
    engine = Engine(**options)
    active, seq, i = [], count(), 0
    while i < len(events) or active or engine.timer() is not None or engine.pending:
        times = [engine.timer(), events[i].at if i < len(events) else None,
                 active[0][0] if active else None]
        now = min(x for x in times if x is not None)
        while i < len(events) and events[i].at == now:
            engine.arrive(events[i])
            i += 1
        engine.flush(now)
        while active and active[0][0] == now:
            end, _, job = heapq.heappop(active)
            engine.finish(job, end - service, end, fake(job, service))
        while engine.pending and len(active) < engine.slots:
            job = engine.take(now)
            if job:
                heapq.heappush(active, (now + service, next(seq), job))
    return dict(engine.out, mode="simulation", service=service)


def realtime(events, model, *, max_calls=500, **options):
    """Non-blocking replay. On provider error, abort instead of inventing a score."""
    validate(events)
    engine = Engine(**options)
    active, i, submitted = {}, 0, 0
    origin = time.monotonic_ns()

    def clock():
        return (time.monotonic_ns() - origin) // 1_000_000

    def invoke(job):
        start = clock()
        return start, model(job)

    with ThreadPoolExecutor(max_workers=engine.slots) as pool:
        while i < len(events) or active or engine.timer() is not None or engine.pending:
            now = clock()
            while i < len(events) and events[i].at <= now:
                # If the OS woke us late, process all arrivals before publishing.
                # Never backdate a rule-based notice to its scheduled wake-up.
                engine.arrive(events[i])
                i += 1
            engine.flush(now)
            for future in list(active):
                if future.done():
                    start, reply = future.result()
                    engine.finish(active.pop(future), start, clock(), reply)
            while engine.pending and len(active) < engine.slots:
                job = engine.take(clock())
                if job:
                    if submitted >= max_calls:
                        raise RuntimeError("local model call budget exceeded")
                    submitted += 1
                    active[pool.submit(invoke, job)] = job
            deadlines = [engine.timer(), events[i].at if i < len(events) else None]
            due = min((x for x in deadlines if x is not None), default=None)
            timeout = max(0, due - clock()) / 1000 if due is not None else None
            if active:
                wait(active, timeout=timeout, return_when=FIRST_COMPLETED)
            elif timeout:
                time.sleep(timeout)
    return dict(engine.out, mode="realtime")
