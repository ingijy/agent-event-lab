"""One resumable, side-effect-free review. No automatic redo of transport errors."""
import threading

from eventlab.model import ClientStop, Reply
from eventlab.triage import Review, feed
from eventlab.domain import Event
from .mixed import Mixed, PREFIX, SUFFIX

INTERRUPTED = "client_yield"
OFFSETS = (0, 60, 280, 480, 760, 980, 1240)
READY = 210


def schedule():
    seq = []
    for i, offset in enumerate(OFFSETS):
        for role in (0, 1):
            arms = ("W", "Y") if (role+i) % 2 == 0 else ("Y", "W")
            seq.extend((role, offset, arm) for arm in arms)
    for n, order in enumerate((seq, seq[::-1])):
        for role, offset, arm in order:
            yield dict(repeat=n, role=role, offset=offset, arm=arm)


def inputs(case, sample):
    events = [e for e in feed(sample["messages"][:8]) if e.source == "group"]
    q = Event(READY + case["offset"], "chat", "q", 1, PREFIX + "31 + 18" + SUFFIX)
    return events + [q]


class Yielding(Mixed):
    def __init__(self, arm, role):
        if arm not in ("W", "Y"):
            raise ValueError("unsupported condition")
        super().__init__("local", role)
        self.interruptible = arm == "Y"
        self.waiting = threading.Event()
        self.out.update(arm=arm, interruptions=0)
        self.redo = None

    def arrive(self, event):
        super().arrive(event)
        if event.source == "chat" and any(e[2].kind == "chat" for e in self.pending):
            self.waiting.set()

    def valid_review(self, job):
        return (isinstance(job, Review) and bool(job.cards) and len(job.events) == len(job.cards)
                and all(self.state.current(c) for c in job.cards)
                and all(self.state.latest.get((e.source, e.key)) == e for e in job.events))

    def take(self, at):
        job = super().take(at)
        if job is not None and job.kind == "chat":
            self.waiting.clear()
        elif job is not None and job is self.redo and not self.valid_review(job):
            raise ValueError("review changed before restart")
        return job

    def finish(self, job, start, end, reply):
        if reply.finish_reason != INTERRUPTED:
            return super().finish(job, start, end, reply)
        if (not self.interruptible or self.redo is not None or not self.waiting.is_set()
                or not self.valid_review(job) or reply.text or reply.usage is not None
                or reply.first_ms is None or not any(x[2].kind == "chat" for x in self.pending)):
            raise ValueError("unsafe or repeated interruption")
        self.record_call(job, start, end, None, INTERRUPTED)
        self.out["interruptions"] += 1
        self.redo = job
        self.unstarted += len(job.events)
        self.queue(job)


class Controlled:
    """One worker. The owner signals an actual queued question using an Event."""
    def __init__(self, engine, model):
        self.engine, self.model = engine, model
        self.discarded = 0

    def __call__(self, job):
        armed = self.engine.interruptible and isinstance(job, Review) and not self.discarded
        try:
            a = self.model(job, interrupt=self.engine.waiting.is_set if armed else None)
        except ClientStop as exc:
            if not armed or not self.engine.waiting.is_set() or exc.content_bytes <= 0:
                raise
            self.discarded = exc.content_bytes
            # Internal marker only. No partial text can reach select(), even on reconstruction.
            return Reply("", exc.first_ms, None, INTERRUPTED)
        if a.finish_reason == INTERRUPTED:
            raise ValueError("a server cannot generate the local interruption marker")
        return a
