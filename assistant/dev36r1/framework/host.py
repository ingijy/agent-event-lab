"""One host turn for two independent feeds and one authenticated owner."""
from collections import deque
from queue import Full
from threading import Lock
from time import perf_counter_ns


class Host:
    """One consumer calls step(). Producers only receive their own input function."""

    def __init__(self, owner, urgent_source, ordinary_source, *, capacity, timeout):
        if urgent_source == ordinary_source:
            raise ValueError("one queue per source")
        if (type(capacity) is not int or capacity < 1 or
                type(timeout) not in (int, float) or not 0 < timeout <= 120):
            raise ValueError("positive capacity and admission timeout required")
        self._owner = owner
        self._urgent = owner.box.port(urgent_source)
        self._ordinary = owner.box.port(ordinary_source)
        self._capacity, self._timeout = capacity, timeout
        self._queues = {k: deque() for k in ("owner", "urgent", "ordinary")}
        self._lock, self._sending = Lock(), Lock()
        self.blocked = {}  # consumer only; remove a key only after resolving its failure

    def _put(self, lane, send, *args):
        ready = perf_counter_ns()
        if lane == "owner":
            if type(args[0]) is not int or type(args[1]) is not str or not 1 <= len(args[1]) <= 2000:
                raise ValueError("expected owner sequence and input line")
        elif type(args[0]) is not str or not 1 <= len(args[0]) <= 64:
            raise ValueError("expected a source key")
        with self._lock:
            rows = self._queues[lane]
            if len(rows) >= self._capacity:
                raise Full(lane)
            rows.append((ready, send, args))

    def personal(self, seq, text, *, work=False):
        """Authenticated caller only. Share one increasing sequence across both methods."""
        self._put("owner", self._owner.work if work else self._owner.post, seq, text)

    def urgent(self, key):
        self._put("urgent", self._urgent.notify, key)

    def ordinary(self, key):
        self._put("ordinary", self._ordinary.notify, key)

    def pending(self):
        with self._lock:
            return {k: len(rows) for k, rows in self._queues.items()}

    def step(self):
        """Once per host turn. Report admissions, not final user receipts."""
        if not self._sending.acquire(blocking=False):
            raise RuntimeError("step() is already running")
        try:
            return self._step()
        finally:
            self._sending.release()

    def _step(self):
        log = []
        for lane, limit in (("owner", 1), ("urgent", 1), ("ordinary", 16)):
            rows = self._queues[lane]
            for _ in range(limit):
                with self._lock:
                    if not rows or lane in self.blocked:
                        break
                    ready, send, args = rows[0]
                record = dict(lane=lane, ref=args[0], ready_ns=ready)
                log.append(record)
                start = perf_counter_ns()
                record["wait_ns"] = start - ready
                try:
                    result = send(*args, timeout=self._timeout)
                except Exception as exc:
                    record["error"] = type(exc).__name__
                    self.blocked[lane] = record
                    break  # leave that head in place, continue other inputs
                finally:
                    record["sdk_ns"] = perf_counter_ns() - start
                if lane == "owner":
                    record["admitted_ms"] = result.at
                else:
                    record["results"] = result  # inspect every Result, including unresolved
                with self._lock:
                    rows.popleft()
        return log
