"""A finite, process-local input port for trusted adapters and one scheduling thread."""
import threading
import time
from collections import deque
from concurrent.futures import Future
from dataclasses import replace

from .domain import Event
from .runtime import dispatch, wait_for_work


class _OrderedControl(Event):
    """Route the acknowledgement. Ordering never grants a read or an edit."""
    __slots__ = ()


class LiveInbox:
    """The queue is bounded. Engine state, pending jobs and the trial log have separate lifetimes.

    Trusted code must select the source and key. Never pass an external document or
    an incoming chat message as keyword arguments to post().
    """
    def __init__(self, *, capacity=256, reserve=8, max_events=10_000):
        if (not all(type(n) is int for n in (capacity, reserve, max_events))
                or not 0 <= reserve < capacity or max_events < 1):
            raise ValueError("invalid input capacity")
        self.capacity, self.reserve, self.limit = capacity, reserve, max_events
        self._lock = threading.Condition()
        self._items = deque()
        self._posting_work = {}  # Only in-flight producers, never user text.
        self._personal = {}  # key -> (ordered owner port, last accepted sequence)
        self._wake = Future()
        self._closed = self._started = False
        self._accepted = self._consumed = self._peak = self._rejected = self._wait_ms = 0
        self.origin = time.perf_counter_ns()

    def clock(self):
        return (time.perf_counter_ns() - self.origin) // 1_000_000

    def post(self, source, key, seq, value, *, issued=None, timeout=1.0, ordered=False):
        """Wait only for admission. A rejection is visible to the caller and in the counters."""
        turn = _OrderedControl if source == "control" and ordered else Event
        return self._admit(turn(self.clock(), source, key, seq, value, issued), timeout, ordered=ordered)

    def _superseded(self, offer):
        """Internal admission predicate, read-only under the queue condition."""
        return False

    def _post_work(self, offer, timeout):
        # Announce before waiting for capacity. Keep only the key and
        # sequence, and forget failed or timed-out attempts immediately.
        token = object()
        with self._lock:
            self._posting_work[token] = (offer.key, offer.seq)
        try:
            return self._admit(offer, timeout, ordered=True)
        finally:
            with self._lock:
                del self._posting_work[token]

    def _work_handoff(self, key, seq):
        # A producer may transition from waiting to admitted between the
        # queue snapshot and the handoff. Observe both under the same lock.
        with self._lock:
            return (self._personal.get(key) == (True, seq)
                    and not any(k == key and n > seq for k, n in self._posting_work.values()))

    def _admit(self, offer, timeout, *, ordered=False, bind_key=None):
        if not 0 <= timeout <= 120:
            raise ValueError("invalid producer timeout")
        before, source = offer.at, offer.source
        personal = source in ("control", "chat")
        if type(ordered) is not bool or ordered and not personal:
            raise ValueError("ordered admission is for personal input only")
        ceiling = self.capacity if personal else self.capacity - self.reserve

        def invalid_turn():
            mode, last = self._personal.get(offer.key, (ordered, 0))
            return personal and (ordered != mode or ordered and offer.seq <= last)

        with self._lock:
            # Bad input is not a dropped event. A competing writer can change
            # validity during a capacity wait, so include it in the predicate.
            self._lock.wait_for(lambda: self._closed or self._accepted >= self.limit
                                or len(self._items) < ceiling or invalid_turn()
                                or self._superseded(offer), timeout)
            if self._superseded(offer):
                return None
            if invalid_turn():
                raise ValueError("本人输入须始终用同一类入口，问题和设置共用递增序号")
            if self._closed:
                raise RuntimeError("inbox closed")
            if self._accepted >= self.limit:
                self._rejected += 1
                raise OverflowError("session event budget exhausted")
            if len(self._items) >= ceiling:
                self._rejected += 1
                raise TimeoutError("input capacity exhausted")
            accepted = self.clock()
            # Bind an internal key only after winning a slot. Failed posts
            # must not consume names, and accepted handles follow queue order.
            if bind_key is not None:
                event = replace(offer, at=accepted, key=bind_key())
            else:
                event = offer if accepted == before else replace(offer, at=accepted)
            if personal:
                self._personal[offer.key] = (ordered, event.seq)
            self._items.append(event)
            self._accepted += 1
            self._peak = max(self._peak, len(self._items))
            self._wait_ms = max(self._wait_ms, accepted - before)
            if not self._wake.done():
                self._wake.set_result(None)
            if self._accepted == self.limit or personal:
                self._lock.notify_all()
            return event

    def close(self):
        """No more arrivals. Accepted work and outstanding timers will drain."""
        with self._lock:
            self._closed = True
            if not self._wake.done():
                self._wake.set_result(None)
            self._lock.notify_all()

    def live(self):
        with self._lock:
            return bool(self._items) or not self._closed

    def due(self, at):
        with self._lock:
            return bool(self._items) and self._items[0].at <= at

    def read_boundary(self):
        """Capture admitted immutable events and the publication clock together.

        Leave the queue and its capacity intact. No engine or receiver code runs
        under the admission lock.
        """
        with self._lock:
            return self.clock(), tuple(self._items)

    def pop_due(self, at):
        with self._lock:
            if not self._items or self._items[0].at > at:
                return None
            event = self._items.popleft()
            self._consumed += 1
            if not self._items and not self._closed:
                self._wake = Future()
            self._lock.notify_all()
            return event

    def pause(self, active, deadline, *, schedule_changed=None):
        with self._lock:
            if self._items:
                return
            # Snapshot the wake-up under the same lock used by post and close.
            # Future retains a signal even when it arrives just before wait().
            waiters = list(active)
            if not self._closed:
                waiters.append(self._wake)
                if schedule_changed is not None:
                    waiters.append(schedule_changed)
        wait_for_work(waiters, deadline, self.clock)

    def status(self):
        with self._lock:
            return dict(accepted=self._accepted, consumed=self._consumed, peak=self._peak,
                        rejected=self._rejected, max_admission_ms=self._wait_ms,
                        complete=self._closed and self._accepted == self._consumed and not self._rejected)

    def run(self, model, engine, *, max_calls=500):
        with self._lock:
            if self._started:
                raise RuntimeError("only one consumer per trial")
            self._started = True
        try:
            result = dispatch(self, model, engine, max_calls=max_calls)
        finally:
            self.close()
        return dict(result, ingress=self.status())
