"""Connect two independently versioned sources to one EventHub.

A job specifies a post, never a recipient. A trusted roster says who currently
holds the post. Neither grants access. Keep one board per finite local session.
Give each registered adapter just its own bound method, never the board or a
generic dispatcher. Network data is not a method name, grant or source identity.
"""
from collections import defaultdict
from dataclasses import dataclass
from threading import Lock
from types import MappingProxyType

from .assignments import _principal
from .facts import Feed, _ms
from .hub import EventHub
from .mailboxes import _name, require_check


@dataclass(frozen=True)
class Basis:
    """Exact trusted inputs for allow(person, basis, purpose). Zero means absent."""
    key: str
    version: int
    scope: str
    role: str
    roster_version: int


@dataclass(frozen=True)
class _Job:
    post: tuple[str, str]
    text: str
    state: str
    start: int
    until: int | None
    due: int | None


@dataclass(frozen=True)
class _Duty:
    holder: str | None
    start: int
    until: int | None


def _bounds(version, start, until):
    if not _ms(version):
        raise ValueError("版本须为正整数")
    if until is not None and _ms(until) <= _ms(start):
        raise ValueError("有效期须晚于生效时刻")
    _ms(start)


def _update(store, key, version, fact, limit):
    """A disputed revision is unusable, even if a matching packet returns."""
    if key in store:
        seen, old = store[key]
        if version < seen or version == seen and (old is None or fact == old):
            return False
        if version == seen:
            fact = None
    elif len(store) >= limit:
        raise OverflowError("超过本次会话的记录上限")
    store[key] = version, fact
    return True


class DutyBoard:
    """One current job per key and one current holder per (scope, role).

    Construct before EventHub, register board.feed once, then bind(hub, name).
    Updates are full snapshots. A future replacement supersedes the old one
    now, not at its start. Times are absolute milliseconds on hub.clock().
    A bot message or roster entry alone can never authorize a write.

    allow(person, basis, purpose) must check both live sources locally and
    return literal True. Purposes: read, push, invalidate (body-free only).
    Invalidation may still be granted to a former holder. It must not imply
    permission to read. Refresh affected keys after a grant changes. Keep
    callbacks synchronous, side-effect-free and free of I/O. As for Feed,
    the host owns atomicity of authorization and the actual receiver write.

    Methods return intake results, never proof of receipt. A call may raise
    on a full queue after storing the snapshot. Drain it and call flush()
    to announce outstanding changes. No implicit retry or new thread.
    """

    def __init__(self, allow):
        require_check(allow)
        self._allow = allow
        self._port = None
        self._writer, self._lock = Lock(), Lock()
        self._jobs, self._roster, self._view, self._pending = {}, {}, {}, {}
        self._links = defaultdict(dict)
        self.feed = Feed(self._get, self._permit,
                         states={s: s for s in ("open", "done", "cancelled", "unverified")})

    def bind(self, hub, name):
        """Bind once. Numeric watches and comparison feeds have different semantics."""
        with self._writer:
            if (self._port is not None or not isinstance(hub, EventHub)
                    or hub.feeds.get(_name(name)) is not self.feed or name in hub.watches
                    or sum(f is self.feed for f in hub.feeds.values()) != 1):
                raise ValueError("请为岗位任务单独绑定一次来源")
            self._port, self._limit = hub.port(name), hub.limit
        return self

    def _ready(self):
        if self._port is None:
            raise RuntimeError("请先绑定岗位任务来源")

    def _get(self, key):
        with self._lock:
            return self._view[key][1]

    def _permit(self, person, key, version, purpose):
        with self._lock:
            current = self._view[key]
        basis, row = current
        if version != row["version"] or basis is None:
            return False
        if purpose != "invalidate" and (purpose not in ("read", "push")
                                        or person not in row["participants"]):
            return False
        allowed = self._allow(person, basis, purpose) is True
        with self._lock:
            return allowed and self._view.get(key) is current

    def _project(self, key):
        version, job = self._jobs[key]
        old = self._view.get(key)
        basis = None
        row = dict(state="unverified", participants=(), text="")
        if job is not None:
            rv, duty = self._roster.get(job.post, (0, None))
            basis = Basis(key, version, *job.post, rv)
            if job.state != "open":
                row["state"] = job.state
            elif duty is not None and duty.holder is not None:
                start = max(job.start, duty.start)
                until = min((t for t in (job.until, duty.until) if t is not None), default=None)
                if until is not None and until <= start:
                    row["state"] = "cancelled"
                else:
                    row.update(state="open", participants=(duty.holder,), text=job.text,
                               start=start, until=until, due=job.due)
        # The visible action is a separate revision from either raw counter.
        # Coalesce unchanged facts but always replace the authority witness.
        # A close, transfer, change of content or interval ends continuity.
        if old is not None and dict(row, version=old[1]["version"]) == old[1]:
            public = old[1]
        else:
            revision = 1 if old is None else old[1]["version"] + 1
            public = MappingProxyType(dict(row, version=revision))
        self._view[key] = (basis, public)
        self._pending[key] = None

    def job(self, key, version, scope, role, text="", *, state="open",
            start=0, until=None, due=None, timeout=1.0):
        """Update one job. Close with an explicit done or cancelled revision."""
        _name(key)
        _bounds(version, start, until)
        if due is not None:
            _ms(due)
        if type(state) is not str or state not in ("open", "done", "cancelled", "unverified"):
            raise ValueError("未知任务状态")
        if (type(text) is not str or len(text) > 2000 or text and not text.isprintable()
                or state == "open" and not text.strip()):
            raise ValueError("开放事项须提供单行正文，至多 2000 字")
        post = _principal(scope), _principal(role)
        item = _Job(post, text, state, start, until, due)
        with self._writer:
            self._ready()
            with self._lock:
                old = self._jobs.get(key, (0, None))[1]
                if not _update(self._jobs, key, version, item, self._limit):
                    return ()
                if old is not None and old.state == "open":
                    previous = self._links[old.post]
                    previous.pop(key)
                    if not previous:
                        del self._links[old.post]
                if self._jobs[key][1] is not None and item.state == "open":
                    self._links[post][key] = None
                self._project(key)
            return self._send((key,), timeout)

    def roster(self, scope, role, version, holder, *, start=0, until=None, timeout=1.0):
        """Update only this post. None explicitly withdraws evidence of its holder."""
        post = _principal(scope), _principal(role)
        _bounds(version, start, until)
        item = _Duty(None if holder is None else _principal(holder), start, until)
        with self._writer:
            self._ready()
            with self._lock:
                if not _update(self._roster, post, version, item, self._limit):
                    return ()
                keys = tuple(self._links.get(post, ()))
                for key in keys:
                    self._project(key)
            return self._send(keys, timeout)

    def _send(self, keys, timeout):
        # Consumers can read fresh grants while the caller waits for space.
        if not keys:
            return ()
        results = self._port.refresh(keys, timeout=timeout)
        for key in keys:
            self._pending.pop(key, None)
        return results

    def flush(self, *, timeout=1.0):
        with self._writer:
            self._ready()
            return self._send(tuple(self._pending), timeout)

    def refresh(self, keys=None, *, timeout=1.0):
        """Recheck current access, without accepting a new business revision."""
        with self._writer:
            self._ready()
            if isinstance(keys, (str, bytes)):
                raise ValueError("请提供件号序列")
            wanted = {}
            for key in self._jobs if keys is None else keys:
                if _name(key) not in self._jobs:
                    raise KeyError(key)
                wanted[key] = None
            self._pending.update(wanted)
            return self._send(tuple(wanted), timeout)
