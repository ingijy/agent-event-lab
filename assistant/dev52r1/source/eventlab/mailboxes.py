"""Bind several trusted inbox adapters to one person's finite live session.

Local revisions are comparable only within one (account, item). One irreversible
display check belongs to that account. This module does not authenticate mail.
"""
from collections.abc import Callable, Mapping
from dataclasses import InitVar, dataclass
from inspect import iscoroutinefunction
import re

from .domain import Event
from .ingress import LiveInbox


_UNSPECIFIED = object()


@dataclass(frozen=True, kw_only=True)
class _Envelope(Event):
    # This is trusted source metadata like recipient, not a wire event field.
    # InitVar keeps it out of asdict. Queue admission uses dataclasses.replace.
    access_since: InitVar[int | None] = None

    # A complete assignment can compare its current facts with an actual
    # receipt. Only replay uses a numeric reference instead of an opaque token.
    obligation: InitVar[bytes | int | None] = None

    def __post_init__(self, access_since, obligation):
        super().__post_init__()
        if access_since is not None and (type(access_since) is not int or not 0 < access_since < self.seq):
            raise ValueError("请核实连续授权变化对应的事项顺序")
        if obligation is not None:
            if (access_since is not None or not (
                    type(obligation) is bytes and len(obligation) in (0, 32)
                    or type(obligation) is int and 0 <= obligation < self.seq)):
                raise ValueError("请核实任务与实际收件的对应关系")
        object.__setattr__(self, "access_since", access_since)
        object.__setattr__(self, "obligation", obligation)


@dataclass(frozen=True)
class _Direct(_Envelope):
    recipient = True


@dataclass(frozen=True)
class _Assigned(_Direct):
    # Selected by the trusted host, never by looking at the item text.
    assigned = True
    lookup_only = False


@dataclass(frozen=True)
class _Ordinary(_Envelope):
    recipient = False


class _Copy(_Direct):
    """Host-confirmed informational recipient. This is not an assignment."""
    copy_only = True


class _Urgent(_Assigned):
    urgent = True


class _LookupAssignment(_Assigned):
    """Can be read when requested. This snapshot offers no push."""
    lookup_only = True


class _LookupUrgent(_Urgent):
    lookup_only = True


class _WatchAlert(_Direct):
    """An urgent personal subscription, without a work assignment."""
    urgent = alert_only = True


class _DeviceAlert(_WatchAlert):
    """A Watch explicitly bound to device-only scope by the host."""
    device_alert = True


class _Waiting(_Ordinary):
    """Only the state is visible, never a waiting item's content."""
    waiting = True


class _Unverified(_Ordinary):
    """A previously relevant task lost its basis. Do not infer its current state."""
    unverified = True


class _Withheld(_Unverified):
    """An active item with no deliverable body. Never infer a withdrawal."""
    withheld = True


class _Unresolved(_Waiting):
    """No inferred assignee. Carries no user-supplied text."""
    waiting = "unresolved"


def require_check(check):
    if (not callable(check) or iscoroutinefunction(check)
            or iscoroutinefunction(check.__call__)):
        raise TypeError("check_mail 需要宿主的同步核对函数")


def _name(text):
    if not isinstance(text, str) or not re.fullmatch("[a-z0-9_-]{1,64}", text):
        raise ValueError("信箱代号和件号限 1 到 64 个小写英文字母、数字、下划线或短横线")
    return text


@dataclass(frozen=True)
class _Mailbox:
    box: "Mailboxes"
    account: str

    def post(self, key, seq, value, *, direct=_UNSPECIFIED, copy_only=False, issued=None, timeout=1.0):
        """copy_only is a host-confirmed role. It never grants a read or push."""
        return self.box._letter(self.account, key, seq, value, direct=direct,
                                copy_only=copy_only, issued=issued, timeout=timeout)


@dataclass(frozen=True)
class _Terminal:
    """Bound only to the host collecting this check. No message input."""
    box: "Mailboxes"
    account: tuple
    caption: str | Callable[[str, int, int], str]

    def post(self, key, seq, code, *, issued=None, timeout=1.0):
        if type(code) is not int or not -(2**31) <= code < 2**32:
            raise ValueError("请只提交核实的整数退出码")
        if type(seq) is not int or seq < 1:
            raise ValueError("请提交正整数版本")
        key = _name(key)
        if callable(self.caption):
            # Only the authenticated host can install the renderer. The
            # producer never supplies a body or chooses the delivery class.
            text = self.caption(key, seq, code)
            if type(text) is not str or not text.strip() or not text.isprintable() or len(text) > 2000:
                raise ValueError("请提供可显示的单行检查结果")
        else:
            text = f"{self.caption} · 退出码 {code}" if code else "当前无可投递任务"
        return self.box._letter(self.account, key, seq, text, direct=code != 0,
                                issued=issued, timeout=timeout)


class Mailboxes(LiveInbox):
    """A LiveInbox with account-bound posting and mandatory per-account checks.

    Configure once with {unique_alias: local_check}. Call
    box.mailbox(alias).post(local_key, revision, text). Each check sees the local key, the
    exact revision and 'read', 'push' or 'invalidate'. Use only with Session.
    All accounts must belong to the same authenticated person. Never choose the
    account from a message body. Only accepted local evidence can authorize reads.

    With explicit_recipients=True every post requires direct=True or False from
    the authenticated source, separately from the content and the lookup grant.
    A new revision with direct=False withdraws the previous direct copy. When
    False (legacy fixtures), the synthetic @我 prefix still marks a recipient.

    terminals={alias: (caption, check)} opts into independent local alerts.
    Use a short fixed caption, or bind a synchronous host function
    (key, revision, code) -> single-line report for the exact immutable
    result. Never copy untrusted message data into that report.
    Give terminal(alias) only to a trusted collector. Submit one immutable
    integer exit code per revision. Nonzero alerts require read, status and push.
    Zero withdraws the prior alert with invalidate only. Reads require read and
    status. The callback check(key, revision, purposes) must grant
    the entire frozenset for this owner and current version in one decision.
    As with ordinary inboxes serialize permission changes through final display.
    """
    def __init__(self, checks, *, explicit_recipients=False, terminals=None, **options):
        if type(explicit_recipients) is not bool:
            raise TypeError("explicit_recipients must be a bool")
        self._explicit_recipients = explicit_recipients
        super().__init__(**options)
        if not isinstance(checks, Mapping) or not (checks or terminals):
            raise ValueError("须逐个绑定信箱代号和核对函数")
        self._accounts = {}
        for name, check in checks.items():
            require_check(check)
            self._accounts[_name(name)] = check
        self._terminals = {}
        if terminals is not None:
            if not isinstance(terminals, Mapping) or not explicit_recipients:
                raise ValueError("本机检查需要显式绑定独立来源")
            for name, (caption, check) in terminals.items():
                require_check(check)
                if callable(caption):
                    require_check(caption)
                elif (type(caption) is not str or not caption.strip()
                      or not caption.isprintable() or len(caption) > 128):
                    raise ValueError("请提供可显示的本机检查名称")
                # Ordinary aliases are always strings, even with the same spelling.
                account = ("terminal", _name(name))
                self._terminals[account] = _Terminal(self, account, caption)
                self._accounts[account] = check
        # Session-local handles also support full-length keys in both fields.
        # Allocate once under the queue lock. Do not hold it while waiting for
        # admission or invoking host callbacks. Neither table contains bodies.
        self._handles = {}
        self._origins = {}

    def terminal(self, name):
        account = ("terminal", _name(name))
        if account not in self._terminals:
            raise ValueError("未绑定该本机检查")
        return self._terminals[account]

    def mailbox(self, name):
        if _name(name) not in self._accounts:
            raise ValueError("未绑定该信箱")
        return _Mailbox(self, name)

    def post(self, source, key, seq, value, **options):
        if source == "inbox":
            raise ValueError("请通过 mailbox(信箱代号) 投递来信")
        return super().post(source, key, seq, value, **options)

    def _direct_type(self, account):
        return _WatchAlert if account in self._terminals else _Direct

    def _urgent_type(self, account):
        return _Urgent

    def _letter(self, account, key, seq, value, *, direct, issued, timeout, urgency=False,
                private_status=None, copy_only=False, lookup_only=False, access_since=None, obligation=None):
        if account not in self._accounts:
            raise ValueError("未绑定该信箱")
        origin = account, _name(key)
        if type(copy_only) is not bool:
            raise TypeError("copy_only 须为来源确认的布尔值")
        if copy_only and (not self._explicit_recipients or direct is not True or urgency or private_status):
            raise ValueError("仅已确认的本人直送副本可标为知会")
        if self._explicit_recipients:
            if type(direct) is not bool:
                raise TypeError("请用 direct=True 或 False 单独说明收件范围")
            record = _Copy if copy_only else self._direct_type(account) if direct else _Ordinary
            if urgency or private_status:
                if self._direct_type(account) is not _Assigned or direct != urgency or (urgency and private_status):
                    raise ValueError("任务状态须由受信来源确认")
                record = self._urgent_type(account) if urgency else {
                    "waiting": _Waiting, "unresolved": _Unresolved, "unverified": _Unverified,
                    "withheld": _Withheld
                }[private_status]
        else:
            if direct is not _UNSPECIFIED:
                raise TypeError("请先在 Mailboxes 启用 explicit_recipients=True")
            record = Event
        # Only a bound task source can distinguish a lookup from an offer
        # to interrupt. Watch notifications have their own classification.
        if lookup_only and record in (_Assigned, _Urgent):
            record = _LookupUrgent if urgency else _LookupAssignment
        meta = {} if access_since is None else {"access_since": access_since}
        if obligation is not None:
            if self._direct_type(account) is not _Assigned:
                raise ValueError("只有完整任务源可以核对上次实际告知的事项")
            meta["obligation"] = obligation
        offer = record(self.clock(), "inbox", "pending", seq, value, issued, **meta)

        def bind_key():
            # Our own constant-time operation under _admit's queue lock.
            handle = self._handles.get(origin)
            if handle is None:
                handle = "m" + str(len(self._handles) + 1)
                self._handles[origin] = handle
                self._origins[handle] = origin
            return handle

        return self._admit(offer, timeout, bind_key=bind_key)

    def _check(self, handle, seq, purpose):
        with self._lock:
            origin = self._origins.get(handle)
        if origin is None:
            return False
        account, key = origin
        if account in self._terminals:
            if purpose not in ("read", "push", "invalidate"):
                return False
            purpose = (frozenset(("invalidate",)) if purpose == "invalidate"
                       else frozenset((purpose, "read", "status")))
        return self._accounts[account](key, seq, purpose)
