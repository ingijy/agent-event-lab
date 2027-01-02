"""Portable observation adapters. Bind once to a trusted, process-local snapshot.

External records describe events and business facts, never UI actions, user
settings or permission grants. The host supplies identity and live access.
Times are integer milliseconds on the inbox's monotonic clock.
"""
from collections.abc import Mapping
from dataclasses import dataclass, field
from math import isfinite
from types import MappingProxyType

from .assignments import _principal
from .conditions import Columns
from .mailboxes import _name, require_check


def _number(x):
    if not (type(x) is int and abs(x) < 2**63 or type(x) is float and isfinite(x)):
        raise ValueError("读数须为有限数值")
    return x


@dataclass(frozen=True)
class Watch:
    """A personal subscription, specified by the host or authenticated user."""
    comparison: str
    bound: float
    caption: str

    def __post_init__(self):
        if self.comparison not in ("<", "<=", ">", ">="):
            raise ValueError("数值关注须指定比较方向")
        _number(self.bound)
        if type(self.caption) is not str or not self.caption.strip() or len(self.caption)>128 or not self.caption.isprintable():
            raise ValueError("请提供本地可显示的量名和单位")

    def active(self, value):
        x = _number(value)
        return {"<":x < self.bound, "<=":x <= self.bound, ">":x > self.bound, ">=":x >= self.bound}[self.comparison]

    def describe(self):
        # A level episode can span many values. Do not attach an obsolete
        # sample to its durable receipt.
        return f"{self.caption} {self.comparison} {self.bound}"


@dataclass(frozen=True)
class _Fact:
    version: int
    text: str
    participants: frozenset[str] | None
    completed_by: frozenset[str]
    copies: frozenset[str]
    state: str
    requires: frozenset[tuple[str, str]]
    start: int
    due: int | None
    until: int | None
    value: int | float | None
    counts: tuple[int, int] | None = None

    @property
    def finished(self):
        return self.state == "done" or (self.state == "open" and bool(self.participants)
                                        and self.participants <= self.completed_by)


def _members(items):
    if type(items) is str:
        items = [items]
    if type(items) not in (list, tuple, set, frozenset) or len(items)>1024:
        raise ValueError("参与人须为身份标识或标识集合")
    return frozenset(_principal(person) for person in items)


def _refs(items):
    if type(items) not in (list, tuple) or len(items)>64:
        raise ValueError("前置记录须为来源与件号的列表")
    result = set()
    for pair in items:
        if type(pair) not in (list, tuple) or len(pair)!=2:
            raise ValueError("前置记录必须同时指定来源代号和件号")
        result.add((_name(pair[0]), _name(pair[1])))
    return frozenset(result)


def _ms(value):
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("时间须为非负整数毫秒")
    return value


@dataclass(frozen=True)
class Feed:
    """get(key) returns a local row. permit(person,key,version,purpose) must
    return literal True for each grant. Do not perform I/O in either callback.

    columns maps canonical names to source fields. An explicit mapping must be
    complete for that field, including nullable fields. Extra keys are ignored.
    Only explicitly selected fields participate when a mapping is supplied.

    states may explicitly map a source code to "unverified" when the host
    has a new, versioned report that the facts are no longer reliable. This
    never completes an action. Missing data or a read error cannot assert it.

    Optional compare=Columns(...) binds a separate source of two counts.
    Map first, second, version and participants explicitly. This feed can
    issue a personal comparison alert, never an ordinary text assignment.
    Use a separate source for required tasks that must always be delivered.

    Optional get_many(keys) reads the same current rows in one local operation.
    It receives a tuple of at most eight keys from this feed. Return a mapping
    of those keys to immutable rows. Missing or invalid rows grant nothing.
    This is only for body-free corrections of already displayed instructions.
    The source must still serialize changes with final authorization and write.
    Optional check_invalidations(person, requests) answers the same individual
    "invalidate" checks as permit, for one restore pass only. requests is a
    tuple of up to eight (key, business_version) pairs in this feed. Return
    a plain dict keyed by these exact pairs, with a separate True or False
    per pair. Missing results deny that item. An exception, wrong key or
    malformed container fails the pass closed. No row, read, push or other
    permission is implied. Keep permit for ordinary and single-item checks.
    Both callbacks must consult the same authority. The host must serialize
    changes to rights and facts with the final write, as with scalar checks.
    No network or database waiting inside a callback.
    """
    get: object
    permit: object
    columns: Mapping = field(default_factory=dict)
    states: Mapping = field(default_factory=lambda: {"open":"open","done":"done","cancelled":"cancelled"})

    get_many: object = None
    compare: Columns | None = None
    check_invalidations: object = None

    def __post_init__(self):
        require_check(self.get)
        if self.get_many is not None:
            require_check(self.get_many)
        if self.check_invalidations is not None:
            require_check(self.check_invalidations)
        require_check(self.permit)
        names = set(_Fact.__dataclass_fields__) - {"counts"}
        if self.compare is not None:
            if (type(self.compare) is not Columns or not isinstance(self.columns, Mapping)
                    or not {"version", "participants", "first", "second"} <= self.columns.keys()
                    or {"value", "copies"} & self.columns.keys()):
                raise ValueError("对照来源须单独映射版本、经办人、第一列和第二列。")
            names.update(("first", "second"))
        if (not isinstance(self.columns, Mapping) or not set(self.columns) <= set(names)
                or any(type(v) is not str or not v for v in self.columns.values())
                or len(set(self.columns.values())) != len(self.columns)):
            raise ValueError("请逐列映射已知的事实字段，同一来源列只能使用一次")
        if not isinstance(self.states, Mapping) or not set(self.states.values()) <= {"open","done","cancelled","unverified"}:
            raise ValueError("未知来源状态")
        object.__setattr__(self, "columns", MappingProxyType(dict(self.columns)))
        object.__setattr__(self, "states", MappingProxyType(dict(self.states)))

    def _invalidations(self, person, requests):
        # Never interpret an outage as permission to fall back to a less
        # recent grant, or one answer as a grant for an entire source.
        if not requests:
            return frozenset()
        try:
            result = self.check_invalidations(person, requests)
            if type(result) is not dict or len(result) > len(requests):
                return frozenset()
            allowed = set()
            for pair, decision in result.items():
                if (type(pair) is not tuple or len(pair) != 2 or type(pair[0]) is not str
                        or type(pair[1]) is not int or pair not in requests):
                    return frozenset()
                if decision is True:
                    allowed.add(pair)
            return frozenset(allowed)
        except Exception:
            return frozenset()

    def read(self, key):
        return self._decode(self.get(key))

    def _decode(self, row):
        if not isinstance(row, Mapping):
            raise ValueError("缺少可核实的来源记录。删除请提供有版本的撤销记录")

        def part(name, default=None):
            if name in self.columns:
                return row[self.columns[name]]
            # Supplying a mapping creates a closed schema. An unmapped
            # same-named column in an external payload grants nothing.
            return default if self.columns else row.get(name, default)

        version = _ms(part("version"))
        if not version:
            raise ValueError("来源版本从 1 开始")
        text = part("text", "")
        if type(text) is not str or len(text) > 2000 or not text.isprintable() and text:
            raise ValueError("请提供至多 2000 字的单行正文")
        people = part("participants")
        # Never reinterpret a previously ignored field as a recipient. Only
        # opt in by binding both roles explicitly. Neither implies a grant.
        copies = _members(part("copies")) if "copies" in self.columns else frozenset()
        if copies and people is None:
            raise ValueError("知会与经办必须来自同一份已核实的名单")
        start, due, until = part("start",0), part("due"), part("until")
        if until is not None and _ms(until) <= _ms(start):
            raise ValueError("有效期须晚于生效时刻")
        value = part("value")
        state = self.states[part("state", "open")] if not self.columns or "state" in self.columns else "open"
        counts = None
        if self.compare is not None and state == "open":
            # A count may be zero. An unknown count is not zero or completion.
            if people is None:
                raise ValueError("可行动的对照记录须明确经办人。")
            counts = (_ms(part("first")), _ms(part("second")))
        return _Fact(version, text, None if people is None else _members(people),
                     _members(part("completed_by", ())), copies, state, _refs(part("requires", ())),
                     _ms(start), None if due is None else _ms(due), until,
                     None if value is None else _number(value), counts)
