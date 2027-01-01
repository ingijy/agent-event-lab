"""A transport confirmation can follow an actual private, local write.

A receiver returning True has delivered and confirmed synchronously. Written
is an explicit promise that the person can *already* see this exact message.
A future for enqueueing, attempting delivery or making a later write is not a
Written receipt. Only the single dispatch owner calls the receiver or updates
delivery counts. No executor, model slot or second session is needed.
"""
from concurrent.futures import Future, FIRST_COMPLETED, wait
from dataclasses import dataclass
from time import monotonic_ns
from weakref import WeakSet


@dataclass(frozen=True)
class Written:
    """Return after a visible write. Resolve a distinct confirmation to True.

    The host owns transport I/O and cleanup. An absent, failed or late
    confirmation is an error, not permission to redeliver the visible text.
    """
    confirmation: Future

    def __post_init__(self):
        if not isinstance(self.confirmation, Future):
            raise TypeError("每次实际写出后需要独立的 concurrent.futures.Future 回执")


def _record(future, signal):
    # Do not retain the session, original message or transport exception
    # in a callback. Cancellation must also wake an idle, open inbox.
    at = monotonic_ns()
    ok = (not future.cancelled() and future.exception() is None
          and future.result() is True)
    signal.set_result((at, ok))


class Confirmations:
    """Bounded outstanding writes. Reap completions only on the session owner."""
    def __init__(self, delivered, timeout_ms, limit):
        if type(timeout_ms) is not int or not 1 <= timeout_ms <= 60_000:
            raise ValueError("confirmation_timeout_ms 须为 1 至 60000 的整数")
        if type(limit) is not int or not 1 <= limit <= 1024:
            raise ValueError("max_unconfirmed 须为 1 至 1024 的整数")
        self.delivered = delivered
        self.timeout = timeout_ms * 1_000_000
        self.limit = limit
        self.pending = {}
        self._used = WeakSet()
        self.failed = 0

    def _confirm(self, kind):
        self.delivered[kind] = self.delivered.get(kind, 0) + 1

    def before_write(self):
        self.poll()
        if len(self.pending) >= self.limit:
            # A wait here would invalidate the access check just made.
            raise BufferError("待确认写出已达上限，本条尚未交给接收器")

    def accept(self, kind, result, *, live):
        if result is True:
            self._confirm(kind)
            return
        if type(result) is not Written or not live:
            raise OSError("接收器未确认本次写出，不能判定已送达")
        ack = result.confirmation
        if ack in self._used:
            self.failed += 1
            raise OSError("不同写出不能复用同一确认")
        self._used.add(ack)
        # The lightweight signal holds only completion time and strict success.
        signal = Future()
        self.pending[signal] = (kind, monotonic_ns() + self.timeout)
        ack.add_done_callback(lambda done: _record(done, signal))

    def poll(self):
        if not self.pending:
            return
        now = monotonic_ns()
        error = None
        for signal, (kind, deadline) in tuple(self.pending.items()):
            if signal.done():
                at, ok = signal.result()
            elif now >= deadline:
                at, ok = None, False
            else:
                continue
            del self.pending[signal]
            if ok and at <= deadline:
                self._confirm(kind)
            else:
                self.failed += 1
                error = error or (TimeoutError("已写出，等待接收器确认超时") if at is None or at > deadline
                         else OSError("已写出，接收器未能确认送达"))
        if error is not None:
            raise error

    def _next(self):
        return max(0, min(d for _, d in self.pending.values()) - monotonic_ns())

    def pause(self, inbox, active, deadline):
        """Transport completions do not occupy model slots or alter replay clocks."""
        self.poll()
        if not self.pending:
            return inbox.pause(active, deadline)
        due = inbox.clock() + (self._next() + 999_999) // 1_000_000
        inbox.pause((*active, *self.pending), due if deadline is None else min(due, deadline))
        self.poll()

    def finish(self, *, aborting=False):
        """Account for every visible write, even after the first failure.

        All deadlines are measured from the individual writes. Never renew
        them on abort or wait for the resolutions one at a time.
        """
        failure = None
        while self.pending:
            try:
                self.poll()
            except OSError as exc:
                failure = failure or exc
            if self.pending:
                wait(tuple(self.pending), timeout=self._next() / 1e9, return_when=FIRST_COMPLETED)
        if failure is not None and not aborting:
            raise failure
