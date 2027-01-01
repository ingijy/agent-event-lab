"""Current work from an application-owned, local snapshot.

A notification carries an item key only. Polling and notifications use the
same port. The application authenticates its user and publishes immutable,
monotonically versioned records. Unavailability never means cancellation.
There is no thread or network client here. Times are LiveInbox.clock() ms.
"""
from collections.abc import Mapping
from dataclasses import dataclass, replace
from hashlib import sha256
from threading import Lock

from .mailboxes import Mailboxes, _Assigned, _name, require_check


@dataclass(frozen=True)
class Assignment:
    revision: int
    assignee: str | None
    state: str
    text: str
    starts: int = 0
    expires: int | None = None
    read: bool = False
    push: bool = False
    invalidate: bool = False
    urgent: bool = False
    copies: tuple[str, ...] = ()

    def __post_init__(self):
        if type(self.revision) is not int or not 1 <= self.revision <= (2**63-1)//3:
            raise ValueError("任务版本须为正整数")
        if self.assignee is not None:
            _principal(self.assignee)
        if type(self.copies) is not tuple or len(self.copies) > 1024:
            raise TypeError("知会人须为来源确认的身份标识元组")
        for person in self.copies:
            _principal(person)
        if type(self.state) is not str or self.state not in (
                "waiting", "active", "done", "cancelled", "unresolved", "unverified"):
            raise ValueError("须由来源确认任务状态")
        if (type(self.text) is not str or len(self.text) > 2000 or not self.text.isprintable()
                or self.state == "active" and not self.text.strip()):
            raise ValueError("生效任务须有单行可读内容")
        if (type(self.starts) is not int or self.starts < 0 or self.expires is not None and
                (type(self.expires) is not int or self.expires <= self.starts)):
            raise ValueError("生效期须为本会话的毫秒区间，含起不含止")
        if any(type(flag) is not bool for flag in (self.read, self.push, self.invalidate, self.urgent)):
            raise TypeError("每种许可须分别由来源确认")
        if self.state == "unverified" and (self.read or self.push or self.urgent or self.text or self.assignee or self.copies):
            raise ValueError("暂不可核实的事项仅可撤下旧依据，不能携带正文或授予读取。")

    def phase(self, now):
        # Immutable source revision and a time phase form an ordered mailbox
        # version. Local numbers R1, R2, ... are a third, display-only namespace.
        if now < self.starts:
            return 1, self.starts
        if self.expires is not None and now >= self.expires:
            return 3, None
        return 2, self.expires


def _principal(person):
    if (type(person) is not str or not person or len(person) > 128
            or not person.isprintable() or person != person.strip()):
        raise ValueError("请绑定来源已核实的身份")
    return person


@dataclass(frozen=True)
class Sync:
    """An ingestion result, not evidence of display. Revisions can skip."""
    key: str
    revision: int
    sequence: int
    result: str
    next_ms: int | None


class WorkSource:
    """Serialize admissions per feed. Never hold the state lock across a
    host call or a potentially blocking queue operation.
    """
    def __init__(self, box, account, current):
        require_check(current)
        self._box, self._account, self._current = box, account, current
        self._read_current = current
        self._pending = {}
        self._known = {}
        self._disputed = set()
        self._chain = {}
        self._sent = {}
        self._retry = set()
        self._lock, self._send = Lock(), Lock()

    def _advancing(self, key, old, item):
        # A revision gap or dispute breaks the evidence, even if text matches.
        if (old is None or key in self._disputed
                or item.revision != old.revision + 1):
            self._chain[key] = item.revision

    def _basis(self, key, item, active):
        # EventHub can only project the current state. Its own dependency
        # versions establish continuity, never its redacted assignment.
        if not self._box._complete_assignments:
            return None
        if not active or key in self._disputed or self._known.get(key) != item:
            return b""
        # Only an equality test on the complete immutable business record.
        # A token is private to the live session. Capture stores neither the
        # hidden body nor its digest. No permission or timer can be reused.
        work = replace(item, revision=self._chain[key], read=False, push=False, invalidate=False)
        return sha256(repr(work).encode("utf8")).digest()

    def _load(self, key, *, for_read=False, current=None):
        read = self._read_current if for_read else self._current
        item = (read if current is None else current)(key)
        if type(item) is not Assignment:
            raise ValueError("尚无可信的当前任务。结单须用新版本明确表示")
        with self._lock:
            prior = self._known.get(key)
            if prior is None and len(self._known) >= self._box.limit:
                raise OverflowError("本轮来源件号达到上限")
            if prior is not None and item.revision < prior.revision:
                raise ValueError("来源版本回退，请先核对当前记录")
            if prior is not None and item.revision == prior.revision:
                if key in self._disputed or item != prior:
                    self._disputed.add(key)
                    raise ValueError("同一任务版本存在冲突，须由来源提供新版本")
            else:
                self._advancing(key, prior, item)
                self._known[key] = item
                self._disputed.discard(key)
        return item

    def _state(self, item):
        phase, due = item.phase(self._box.clock())
        active = phase == 2 and item.state == "active" and item.assignee == self._box.person
        seq = 3 * (item.revision - 1) + phase
        return seq, active, due if item.state in ("active", "waiting", "unresolved") else None

    def _copy(self, item, seq):
        # An active assignee takes precedence over a copy for the same person.
        person = self._box.person
        return (item.state == "active" and seq % 3 == 2 and item.read
                and item.assignee != person and person in item.copies)

    def _ended(self, item, current):
        """Loss of permission, a future phase and a wait prove no termination."""
        return item.state in ("cancelled", "done") or (
            item.state == "active" and (current % 3 == 0 or
            item.assignee is not None and item.assignee != self._box.person))

    def _permitted(self, key, seq, purpose, *, retiring=None):
        # Called again immediately before a write, including a voluntary read.
        # A successful pull at notification time is never enough.
        try:
            if retiring is not None and purpose != "retire":
                return False
            item = self._load(key, for_read=purpose == "read", current=retiring)
            current, active, _ = self._state(item)
            with self._lock:
                if (self._known.get(key) != item or key in self._disputed or seq != current):
                    return False
            if purpose == "read" and self._copy(item, current):
                return True
            if purpose == "waiting":
                return (item.assignee == self._box.person and item.state in ("waiting", "unresolved")
                        and item.read and item.phase(self._box.clock())[0] == 2)
            if purpose == "retire":
                # A non-addressed projection can also mean lost read/push access.
                # Check the actual business state and fresh grant together.
                return self._ended(item, current) and item.invalidate
            if purpose == "invalidate":
                # The caller can invalidate only an earlier acknowledged
                # receipt. An active replacement does not imply this grant.
                return item.invalidate
            return active and ((purpose == "read" and item.read) or (purpose == "push" and item.push))
        except Exception:
            if purpose == "push":
                with self._lock:
                    self._retry.add((key, seq))
            return False

    def notify(self, key, *, timeout=1.0):
        """Resolve a key against the trusted source. Neither a recipient nor a
        permission can be supplied by an incoming webhook or message body.
        """
        key = _name(key)
        with self._send:
            item = self._load(key)
            seq, active, due = self._state(item)
            copy = self._copy(item, seq)
            direct = copy or active and (item.read or item.push)
            with self._lock:
                if self._sent.get(key) == seq and (key, seq) not in self._retry:
                    return Sync(key, item.revision, seq, "unchanged", due)
                self._retry.discard((key, seq))
                basis = self._basis(key, item, active)
            # Never put another person's text or unreleased content in capture.
            try:
                status = (item.state if item.state in ("waiting", "unresolved") and
                          item.assignee == self._box.person and item.read and seq % 3 == 2 else None)
                if item.state == "unverified":
                    status = "unverified"
                elif not direct and not status and not self._ended(item, seq):
                    status = "withheld"
                self._box._letter(self._account, key, seq,
                                  item.text if direct else "当前无可投递任务",
                                  direct=direct, issued=None, timeout=timeout,
                                  urgency=active and direct and item.urgent, private_status=status,
                                  copy_only=copy, lookup_only=active and direct and not item.push,
                                  obligation=basis)
            except Exception:
                with self._lock:
                    self._retry.add((key, seq))
                raise
            with self._lock:
                self._sent[key] = seq
                if due is None:
                    self._pending.pop(key, None)
                else:
                    self._pending[key] = due
            return Sync(key, item.revision, seq, "active" if direct else "inactive", due)

    def refresh(self, keys, *, timeout=1.0):
        """Same route as notify. Missing keys do not imply deletion."""
        if isinstance(keys, (str, bytes)):
            raise TypeError("请提供件号序列")
        return [self.notify(k, timeout=timeout) for k in keys]

    def deadline(self):
        with self._lock:
            return min(self._pending.values(), default=None)

    def advance(self, *, timeout=1.0):
        """Invoke from the application's event loop at deadline(). If late,
        an expired item is still denied during any interim disclosure check.
        """
        now = self._box.clock()
        with self._lock:
            keys = [k for k, at in self._pending.items() if at <= now]
        return self.refresh(keys, timeout=timeout)


class AssignmentInbox(Mailboxes):
    """One authenticated principal. Feed aliases and optional ordinary mailbox
    aliases must be disjoint. Use Session(track_mail=True) for corrections.

    Supply the complete record even on a permission-only update. Each new
    snapshot is compared with the last instruction actually delivered. Silent
    changes do not retire that reference or extend a grant. Missing revisions
    and conflicts break equality even after a return to the original value.
    A new revision can correct a prior reference only with a fresh check.
    Use an EventHub feed for
    independently versioned prerequisites or permission-filtered projections.
    """
    _complete_assignments = True

    def __init__(self, person, feeds, *, mail=None, **options):
        self._person = _principal(person)
        if not isinstance(feeds, Mapping) or not (feeds or mail or options.get("terminals")):
            raise ValueError("须绑定至少一个任务来源、已核实信箱或本机检查")
        self._feeds = {_name(k): WorkSource(self, k, read) for k, read in feeds.items()}
        checks = dict(mail) if mail is not None else {}
        if set(checks) & self._feeds.keys():
            raise ValueError("任务来源与普通邮箱代号不能重复")
        checks.update({name: port._permitted for name, port in self._feeds.items()})
        super().__init__(checks, explicit_recipients=True, **options)

    @property
    def person(self):
        return self._person

    def tasks(self, name):
        if _name(name) not in self._feeds:
            raise ValueError("未绑定该来源")
        return self._feeds[name]

    def _direct_type(self, account):
        return _Assigned if account in self._feeds else super()._direct_type(account)

    def mailbox(self, name):
        if _name(name) in self._feeds:
            raise ValueError("任务来源只接收件号，请用 tasks(来源).notify(件号)")
        return super().mailbox(name)
