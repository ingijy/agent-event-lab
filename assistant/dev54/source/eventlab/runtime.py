"""One admission and delivery implementation, two clocks."""
import heapq
import http.client
import time
from collections import deque
from contextlib import contextmanager
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import replace
from itertools import chain, count, islice, takewhile

from .domain import State, VERIFY, excerpt, read_intent
from .model import Job, StreamError, fake

METHODS = ("fifo", "direct", "batch", "delta", "hybrid", "relay", "stable", "no_guard", "global_rev")
RULE_METHODS = ("rule_first",)
ALL_METHODS = METHODS + RULE_METHODS


class Engine:
    def __init__(self, method="delta", slots=1, window=400, *, facts=False):
        if method not in ALL_METHODS or slots not in (1, 2) or not 1 <= window <= 60000:
            raise ValueError("invalid scheduling parameters")
        self.method, self.slots, self.window = method, slots, window
        self.state = State(global_revision=method == "global_rev")
        self.facts = facts
        self.reads = []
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

    def _log_turn(self, event, at, kind, text):
        """Keep the original event available at the echo and local-read boundaries."""
        self.log(at, kind, text)

    def queue(self, job):
        priority = 0 if self.method == "fifo" else job.priority
        heapq.heappush(self.pending, (priority, next(self.sequence), job))
        self.out["max_pending"] = max(self.out["max_pending"], len(self.pending))

    def chat_job(self, event):
        return Job("chat", event.at, (event,))

    def read_kind(self, question):
        return read_intent(question)

    def route_card(self, event, card):
        """Optional local recipient. True means the card needs no further routing."""
        return False

    def read_turn(self, event):
        return self.read_kind(event.value)

    def arrive(self, event):
        at = event.at
        card, reason = self.state.apply(event)
        self._log_turn(event, at, event.source, reason + " · " + event.value)
        if not self.state.digest:
            self.digest_at = None
        elif self.digest_at is None:
            self.digest_at = at + 2000
        if event.source == "control":
            return
        if event.source == "chat":
            intent = self.read_turn(event) if self.facts else None
            if intent:
                self.reads.append((event, intent))
            else:
                self.queue(self.chat_job(event))
        elif card is not None and self.route_card(event, card):
            return
        elif self.method == "rule_first":
            # State already produced this card from a deterministic, validated
            # policy. Keep the model out of the second gate; it still handles
            # free-text chat and group digests. Hold the same short coalescing
            # window as hybrid for screen/inbox so transient cards can expire.
            if card:
                if event.source == "probe":
                    self.probe_pending, self.probe_due = card, at + 250
                elif event.source in {"screen", "inbox"}:
                    self.hold_rule_card(event, card)
                else:
                    self.inline.append(card)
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

    def hold_rule_card(self, event, card):
        if self.flush_at is None:
            self.flush_at = event.at + max(1, self.window // 2)
        self.batch[card.key] = event
        self.candidates[card.key] = card

    def prepare_reads(self, at):
        return [self.state.read(intent, e.value, at) for e, intent in self.reads]

    def affects_read(self, intent, event):
        """Be conservative for controls and for extensions with unknown reads."""
        source = event.source
        if source == "control":
            return True
        if intent == "place":
            return source in ("screen", "organizer") or (source == "group" and event.key == "gate")
        if intent == "probe":
            return source == "probe"
        if intent == "position_unknown":
            return False
        if intent == "mentions":
            if source not in ("inbox", "group"):
                return False
            # Ordinary text can withdraw an existing mention under the same key.
            key = "group/" + event.key if source == "group" else event.key
            return event.addressed or key in self.state.cards
        return True

    def commit_reads(self, answers, started, at):
        for (e, intent), answer in zip(self.reads, answers, strict=True):
            self._log_turn(e, at, "answer", answer)
            self.out["chats"].append(dict(at=e.at, wait=started - e.at, first=None, done=at - e.at,
                                          question=e.value, answer=answer, substituted=False,
                                          at_start=answer, route="state", intent=intent))
        self.reads.clear()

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
            if self.method == "rule_first":
                for card in active:
                    self.publish(card, at, "rule_window")
            elif self.method == "batch":
                self.queue(Job("event", at, tuple(self.batch.values()), active))
            elif active:
                self.queue(Job("event", at, tuple(self.batch[c.key] for c in active), active))
            self.batch, self.candidates, self.flush_at = {}, {}, None
        if self.digest_at is not None and at >= self.digest_at:
            items = self.state.digest
            self.state.digest = {}
            self.digest_at = None
            if items:
                self.queue_digest(at, items)

    def queue_digest(self, at, items):
        sample = tuple(islice(reversed(items.values()), 8))[::-1]
        self.queue(Job("digest", at, sample, count=len(items), epoch=self.state.digest_epoch))

    def current_samples(self, job):
        """A generated summary depends on every sampled revision, not just its rule epoch."""
        if job.epoch != self.state.digest_epoch or "digest" not in self.state.allowed:
            return ()
        return tuple(e for e in job.events if self.state.latest.get((e.source, e.key)) == e)

    def take(self, at):
        while self.pending:
            _, _, job = heapq.heappop(self.pending)
            if job.kind == "chat":
                job = replace(job, context=job.chat_context(self.state, at))
            elif job.kind == "digest":
                kept = self.current_samples(job)
                if not kept:
                    self.log(at, "skip", "汇总入模前已失效")
                    continue
                if kept != job.events:
                    # Count only verifiable samples when the original set changed.
                    job = replace(job, events=kept, count=len(kept))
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

    def record_call(self, job, start, end, usage, reason):
        self.out["calls"].append({
            "kind": job.kind, "ready": job.ready, "start": start, "end": end,
            "bytes": job.content_bytes(), "usage": usage, "items": len(job.events),
            "finish_reason": reason,
            "cards": len(job.cards),
        })

    def provider_error(self, job, start, end, error):
        # The default experiment is all-or-nothing. Interactive engines may record a partial run.
        raise error

    def commit_chat(self, job, start, end, reply):
        """Publish one completed answer. Recording the request is a separate step."""
        r = self.out
        first = None if reply.first_ms is None else start - job.ready + reply.first_ms
        question = job.events[0].value
        current = job.chat_context(self.state, end)
        changed = current != job.context
        answer = ("生成期间状态有变化。最新记录：" + current) if changed else reply.text
        self.log(end, "answer", answer)
        r["chats"].append({
            "at": job.ready, "wait": start - job.ready, "first": first,
            "done": end - job.ready, "question": question, "answer": answer,
            "substituted": changed, "at_start": job.context,
        })
        return answer

    def finish(self, job, start, end, reply):
        r = self.out
        self.record_call(job, start, end, reply.usage, reply.finish_reason)
        if reply.finish_reason not in (None, "stop"):
            r["invalid"] += 1
            self.log(end, "invalid", "模型未正常结束，未交付")
            return
        if job.kind == "chat":
            self.commit_chat(job, start, end, reply)
            return
        if job.kind == "digest":
            kept = self.current_samples(job)
            if not kept:
                self.log(end, "drop", "汇总样本或授权已失效")
                return
            changed = kept != job.events
            text = reply.text
            if changed:
                # No safe way to edit individual facts out of an opaque generation.
                # Quote surviving samples, without another model request.
                text = "部分样本已更新。仍有效的原文样本：" + "；".join(excerpt(e.value) for e in kept)
            r["digests"].append({"at": end, "size": len(kept) if changed else job.count,
                                 "text": text, "substituted": changed})
            self.log(end, "digest", text)
            return
        try:
            cards = job.select(reply.text)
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
        display = card.text
        if card.key == "case" and not self.state.fresh_sample(at):
            display = f"{card.start} ms 时曾记录「{card.text}」，当前读数已过期。"
        # A receiver can decline or fail. Only a successful write is a disclosure.
        self.log(at, "push", display)
        self.seen.add(card.generation)
        self.out["notifications"].append(
            {"at": at, "key": card.key, "text": card.text, "display": display, "route": route}
        )


def validate(events):
    if any(a.at > b.at for a, b in zip(events, events[1:])):
        raise ValueError("unsorted arrival stream")


def simulate(events, *, service=350, **options):
    """At ties, arrivals and rule changes precede completion and new admission."""
    return simulate_engine(events, Engine(**options), service=service)


def simulate_engine(events, engine, *, service=350):
    """Run a fresh engine under the same tie-breaking rules as the reference scenarios."""
    validate(events)
    if not 1 <= service <= 60000:
        raise ValueError("service must be 1..60000 ms")
    active, seq, i = [], count(), 0
    while i < len(events) or active or engine.timer() is not None or engine.pending:
        times = [engine.timer(), events[i].at if i < len(events) else None,
                 active[0][0] if active else None]
        now = min(x for x in times if x is not None)
        while i < len(events) and events[i].at == now:
            engine.arrive(events[i])
            i += 1
        engine.flush(now)
        if engine.reads:
            engine.commit_reads(engine.prepare_reads(now), now, now)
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
    return drive(events, model, Engine(**options), max_calls=max_calls)


class ReplayInput:
    """Known timestamps can supply the next wake-up without an inbound signal."""
    def __init__(self, events):
        validate(events)
        self.events, self.index = events, 0
        self.origin = time.perf_counter_ns()

    def clock(self):
        return (time.perf_counter_ns() - self.origin) // 1_000_000

    def live(self):
        return self.index < len(self.events)

    def due(self, at):
        return self.live() and self.events[self.index].at <= at

    def read_boundary(self):
        at = self.clock()
        remaining = (self.events[i] for i in range(self.index, len(self.events)))
        return at, takewhile(lambda event: event.at <= at, remaining)

    def pop_due(self, at):
        if self.due(at):
            self.index += 1
            return self.events[self.index - 1]
        return None

    def pause(self, active, deadline):
        if self.live():
            at = self.events[self.index].at
            deadline = at if deadline is None else min(at, deadline)
        wait_for_work(active, deadline, self.clock)


def wait_for_work(active, deadline, clock):
    timeout = max(0, deadline - clock()) / 1000 if deadline is not None else None
    if active:
        wait(active, timeout=timeout, return_when=FIRST_COMPLETED)
    elif timeout:
        time.sleep(timeout)


def drive(events, model, engine, *, max_calls=500):
    """Replay through a fresh engine. Commit against a clock sampled after ingestion."""
    return dispatch(ReplayInput(events), model, engine, max_calls=max_calls)


@contextmanager
def _workers(engine, active):
    """After a failed write, join submitted work and preserve only its bill.

    The normal path records a request before attempting its receiver write.
    Unconsumed results must never re-enter delivery or mutate a conversation.
    """
    try:
        with ThreadPoolExecutor(max_workers=engine.slots) as pool:
            yield pool
    except BaseException:
        # The executor has joined both workers. A failed session has no
        # delivery end time for these requests. Never invent an elapsed time.
        for future, job in active.items():
            if future.cancelled():
                continue
            error = future.exception()
            start, reply = (None, error) if error is not None else future.result()
            try:
                usage = getattr(reply, "usage", None)
            except Exception:
                usage = None
            engine.out["calls"].append(dict(kind=job.kind, ready=job.ready,
                start=start, end=None, bytes=None, items=len(job.events),
                cards=len(job.cards), usage=usage, finish_reason="aborted"))
        # Preserve the original exception. Other visible writes still have
        # independent receipts, including when the receiver itself failed.
        confirmations = getattr(engine, "_confirmations", None)
        if confirmations is not None and confirmations.pending:
            confirmations.finish(aborting=True)
        raise


def dispatch(source, model, engine, *, max_calls, admit=None):
    """Single owner of engine state for either real-time source. Only inference runs in workers."""
    bind = getattr(engine, "bind_source", None)
    if bind is not None:
        bound = bind(source)
        if bound is not None:
            source = bound
    active, submitted, clock = {}, 0, source.clock
    report_limit = getattr(engine, "on_chat_limit", "raise") == "report"
    partial = getattr(engine, "serve_backlog", None)
    confirmations = getattr(engine, "_confirmations", None)
    prepare = getattr(engine, "prepare_request", None)

    def can_decline():
        # A local failure receipt needs no inference slot. Never reserve a
        # new request or silently clear any other class of work.
        return report_limit and submitted >= max_calls and engine.pending[0][2].kind == "chat"

    def invoke(job):
        start = clock()
        try:
            return start, model(job)
        except (ConnectionError, TimeoutError, http.client.HTTPException, StreamError) as error:
            return start, error

    def catch_up():
        reads, staged = deque(), deque()
        while True:
            if confirmations is not None and confirmations.pending:
                confirmations.poll()
            now = clock()
            # Give a waiting read a turn even when producers refill each vacancy.
            # Never perform a whole-window flush over an incomplete prefix.
            for _ in range(8):
                event = staged.popleft() if staged else source.pop_due(now)
                if event is None:
                    break
                engine.arrive(event)
                # A page can yield one already observed, inbox-only prefix.
                # Neither the original arrival nor its receiver is on the stack.
                if handoff := getattr(engine, "_inbox_handoff", None):
                    engine._inbox_handoff = None
                    at, count, resume = handoff
                    for _ in range(count):
                        engine.arrive(source.pop_due(at))
                    resume(event)
                now = clock()
            behind = bool(staged) or source.due(now)
            if not behind:
                # The dispatcher can park questions outside the engine. Offer
                # the waiting prefix without consuming or committing it.
                check = getattr(engine, "flush_before_reads", None)
                if check is not None and (reads or engine.reads):
                    check(now, chain(reads, engine.reads))
                else:
                    engine.flush(now)
            reads.extend(engine.reads)
            engine.reads.clear()
            if not reads:
                if behind:
                    # A partial prefix cannot run a general flush. A live
                    # session may still prove a specific write independent
                    # of the tail, or let tool-free chat use the usual pool.
                    if not staged and partial is not None and partial(now, active.values()):
                        return now
                    continue
                return now

            # A receiver can block or admit a correction during the first write.
            # Prepare only one answer, then re-enter admission before the next.
            engine.reads.append(reads[0])
            answers = engine.prepare_reads(now)
            if hasattr(source, "read_boundary"):
                end, pending = source.read_boundary()
            else:
                # Other adapters may only support pop_due. Stage the visible
                # prefix in FIFO order, with a fixed cutoff rather than a moving clock.
                end = clock()
                while (event := source.pop_due(end)) is not None:
                    staged.append(event)
                pending = staged
            expiry = getattr(engine.state, "read_deadline", engine.state.expiry)
            observe = getattr(engine, "commit_checked_read", None)
            if observe is not None:
                # The recorder needs both exact prefixes. Input timestamps can tie.
                pending = tuple(pending)
            if ((expiry is not None and expiry <= end)
                    or engine.state.fresh_sample(now) != engine.state.fresh_sample(end)
                    or any(engine.affects_read(reads[0][1], event) for event in pending)):
                engine.reads.clear()
                continue
            if observe is None:
                engine.commit_reads(answers, now, end)
            else:
                observe(answers, now, end, len(pending))
            reads.popleft()

    with _workers(engine, active) as pool:
        while source.live() or active or engine.timer() is not None or engine.pending:
            catch_up()
            for future in list(active):
                if future.done():
                    start, reply = future.result()
                    deliver = engine.provider_error if isinstance(reply, Exception) else engine.finish
                    job = active[future]
                    at = catch_up()
                    # A same-owner edit can enter between draining a source
                    # and consuming a future. No busy wait or lock over callbacks.
                    guard = getattr(engine, "pending_question_change", None)
                    while guard is not None and guard(job):
                        at = catch_up()
                    # Another input may fail during catch_up. Retain the
                    # future until the call itself has entered the ledger.
                    before = len(engine.out["calls"])
                    try:
                        deliver(job, start, at, reply)
                    except BaseException:
                        if len(engine.out["calls"]) > before:
                            del active[future]
                        raise
                    del active[future]
            while engine.pending and (len(active) < engine.slots or can_decline()):
                at = catch_up()
                if not engine.pending:
                    break
                if can_decline():
                    engine.report_chat_limit(engine.take(at), at)
                    continue
                if len(active) == engine.slots:
                    break
                # An optional reservation can defer a second job. An empty pool
                # must always make progress. New input or completion wakes pause().
                if active and admit is not None and not admit(engine.pending[0][2], tuple(active.values())):
                    break
                job = engine.take(at)
                if job and prepare is not None:
                    job = prepare(job, max_calls - submitted, tuple(active.values()))
                if job:
                    if submitted >= max_calls:
                        raise RuntimeError("local model call budget exceeded")
                    submitted += 1
                    active[pool.submit(invoke, job)] = job
            deadline = engine.timer()
            if confirmations is not None and confirmations.pending:
                if hasattr(source, "pause_for_confirmation"):
                    source.pause_for_confirmation(confirmations, active, deadline)
                else:
                    confirmations.pause(source, active, deadline)
            else:
                source.pause(active, deadline)
        if confirmations is not None:
            confirmations.finish()
    return dict(engine.out, mode="realtime")
