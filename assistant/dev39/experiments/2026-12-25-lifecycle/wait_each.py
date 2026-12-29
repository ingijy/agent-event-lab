"""Wait-then-review-each: hybrid's waiting without merging different items.

The early 05 experiments changed two things at once when comparing delta and
hybrid: the short wait plus the merged model request. This module keeps the
same waiting, priority and publication path, but splits every merged event job
back into one candidate per model call before admission. It is an experiment,
not a new default; ``Engine.method`` remains "hybrid" internally so all state
and guard paths are unchanged.
"""
from dataclasses import replace

from eventlab.runtime import Engine, drive, simulate_engine


class WaitEachEngine(Engine):
    """Use the same waits as hybrid. Split when enqueuing so jobs cannot jump the queue."""

    def __init__(self, method="wait_each", slots=1, window=400):
        if method not in ("wait_each", "hybrid"):
            raise ValueError("wait_each only changes the hybrid comparator")
        super().__init__(method="hybrid", slots=slots, window=window)
        self.out.update(method="wait_each", max_batch_cards=0)

    def queue(self, job):
        if job.kind != "event":
            return super().queue(job)
        self.out["max_batch_cards"] = max(self.out["max_batch_cards"], len(job.cards))
        for event, card in zip(job.events, job.cards, strict=True):
            super().queue(replace(job, events=(event,), cards=(card,)))


def simulate_wait_each(events, *, service=350, slots=1, window=400):
    return simulate_engine(events, WaitEachEngine(slots=slots, window=window), service=service)


def realtime_wait_each(events, model, *, max_calls=500, slots=1, window=400):
    return drive(events, model, WaitEachEngine(slots=slots, window=window), max_calls=max_calls)
