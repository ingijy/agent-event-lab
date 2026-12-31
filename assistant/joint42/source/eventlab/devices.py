"""Bind named low-water sensors to a personal session. No polling or worker threads."""
from dataclasses import asdict, dataclass
from itertools import count
import re

from .domain import Event
from .early import Warnings
from .warning_text import is_warning_request
from .level_intent import bound_input, candidate
from .owner import _OwnerChat, ONCE_TEXT
from .questions import numbered_edit
from .ingress import LiveInbox
from .owner import METER_PREFIX as _PREFIX, OwnerInput, meter_read
from .session import Session
from .meters import MeterSpec, MeterState, _integer
from .schedule import Playback


@dataclass(frozen=True, slots=True)
class DeviceEvent:
    at: int                  # Replaced by LiveInbox when a waiting offer is admitted.
    key: str                 # Alias selected by the host, never by the data.
    generation: int
    operation: str
    seq: int = 0
    sample_ms: int | None = None
    value: int | None = None
    source: str = "device"
    submitted: int | None = None  # clock when offered, before a capacity wait
    recipient = None

    def __post_init__(self):
        if self.submitted is None:
            object.__setattr__(self, "submitted", self.at)
        _integer("at", self.at)
        _integer("submitted", self.submitted, 0, self.at)
        _integer("generation", self.generation, 1)
        if self.source != "device" or type(self.key) is not str or not self.key:
            raise ValueError("invalid device source")
        if self.operation == "sample":
            _integer("sequence", self.seq, 1)
            _integer("sample_ms", self.sample_ms)
            _integer("value", self.value)
        elif self.operation in ("open", "close"):
            if type(self.seq) is not int or self.seq != 0 or self.value is not None or self.sample_ms is not None:
                raise ValueError("connection changes cannot carry readings")
        else:
            raise ValueError("unknown device operation")


@dataclass(frozen=True, slots=True)
class _Port:
    _box: LiveInbox
    _alias: str
    _generation: int
    _maximum: int

    def post(self, seq, sample_ms, value, *, timeout=1.0):
        if any(type(n) is not int or not lo <= n <= hi for n, lo, hi in
               ((seq, 1, 2**63-1), (sample_ms, 0, 2**63-1), (value, 0, self._maximum))):
            raise ValueError("设备只接收范围内的整数序号、采样毫秒和值")
        offer = DeviceEvent(self._box.clock(), self._alias, self._generation,
                            "sample", seq, sample_ms, value)
        return self._box._admit(offer, timeout)

    def close(self, *, timeout=1.0):
        return self._box._admit(DeviceEvent(self._box.clock(), self._alias,
                                            self._generation, "close"), timeout)


class _Watch(Event):
    """Only MeterOwner may tag an individual setting."""
    __slots__ = ()


_WATCH = re.compile(r"(?:(?:只关注设备|改为关注设备) (.+)|关闭设备关注|恢复设备关注)")



class _MeterQuestion(_OwnerChat):
    """Only the authenticated meter port can defer binding until admission."""
    __slots__ = ()


class MeterOwner(OwnerInput):
    """Use the existing ordered personal stream, with optional local controls."""
    def _question(self, seq, value, issued):
        # Ordinary commands and single-use mail lookups were already routed.
        if not numbered_edit(value) and not meter_read(value) and not value.startswith(ONCE_TEXT):
            if _WATCH.fullmatch(value) or is_warning_request(value):
                return _Watch(self.box.clock(), "control", self.key, seq, value, issued)
            if candidate(value):
                return _MeterQuestion(self.box.clock(), "chat", self.key, seq, value, issued)
        return super()._question(seq, value, issued)

class MeterSession(Session):
    """Call open on the trusted host in order. Hand each source only its port.

    For each opted-in alias, warning_ranges[alias] = (min, max) allows the
    authenticated MeterOwner to choose a supplemental threshold. The optional
    synchronous warning_gate(alias, operation, limit, reading) must return True
    for each set, show and push. No I/O, re-entry or waiting in this callback.
    Keep it separate from the host's original low alert and read permissions.
    """
    _local_turns = Session._local_turns + (_Watch,)

    def __init__(self, box: LiveInbox, specs: dict[str, MeterSpec], *, merge_ms=30,
                 warning_ranges=None, warning_gate=None, **options):
        if not (isinstance(box, LiveInbox) or type(box) is Playback) or not specs:
            raise ValueError("须绑定 LiveInbox 与至少一个量")
        if type(merge_ms) is not int or not 0 <= merge_ms <= 60_000:
            raise ValueError("合并窗应为 0 至 60000 毫秒")
        super().__init__(box, **options)
        self._meters = MeterState(specs)
        self._specs = dict(specs)
        if (len(self._specs) > 256 or any(len(k) > 64 or max(map(len, (s.name, s.field, s.unit))) > 80
                                         for k, s in self._specs.items())):
            raise ValueError("设备至多 256 种，代号至多 64 字，名称、字段、单位各至多 80 字")
        self._warnings = Warnings(self._specs, warning_ranges, warning_gate, self.capture)
        self._watch_rows = []
        self._device_status = []
        self._aliases = {s.name: k for k, s in specs.items()}
        if len(self._aliases) != len(specs):
            raise ValueError("同一会话设备显示名不能重名")
        self._generations = {k: count(1) for k in specs}
        self._watch = None  # None = all, "" = none. The global scope always wins.
        self._merge = merge_ms
        self._due = {}
        # The sensor latch records a low episode, not a successful delivery.
        # Losing freshness or a connection cancels its deadline. Only a new,
        # accepted sample may schedule another attempt in the same episode.
        self._undisclosed = set()
        self._asking = set()

    def open(self, alias, *, timeout=1.0):
        if not isinstance(self.source, LiveInbox):
            raise ValueError("隔离回放不能接入设备")
        if type(alias) is not str or alias not in self._specs:
            raise ValueError("未登记的设备")
        gen = next(self._generations[alias])
        self.source._admit(DeviceEvent(self.source.clock(), alias, gen, "open"), timeout)
        return _Port(self.source, alias, gen, self._specs[alias].maximum)

    def _allowed(self, alias):
        return "case" in self.state.allowed and self._watch in (None, alias)

    def _setting(self):
        scope = ("全部" if self._watch is None else
                 self._specs[self._watch].name if self._watch else "已关闭")
        return f"设备关注范围为「{scope}」。" + ("当前总设置不允许设备提醒。" if "case" not in self.state.allowed else "")

    def _configure(self, text):
        name = _WATCH.fullmatch(text)[1]
        if name is not None and name not in self._aliases:
            return "设备名未登记，设置未变。" + self._setting()
        self._watch = self._aliases[name] if name else ("" if text == "关闭设备关注" else None)
        self._due = {k: t for k, t in self._due.items() if self._allowed(k)}
        self._undisclosed = {k for k in self._undisclosed if self._allowed(k)}
        return self._setting()

    def _receive(self, event):
        alias, gen, at = event.key, event.generation, event.at
        if event.operation != "sample":
            applied = (self._meters.open(alias, gen, at) if event.operation == "open"
                       else self._meters.close(alias, gen))
            if applied:
                self._due.pop(alias, None)
            return event.operation if applied else "stale"
        if event.sample_ms > event.submitted:
            return "future"
        update = self._meters.apply(alias, gen, event.seq, event.sample_ms, event.value, at)
        if update.status == "conflict":
            self._due.pop(alias, None)
        elif update.accepted and (event.value > self._specs[alias].low or not self._allowed(alias)):
            self._due.pop(alias, None)
            self._undisclosed.discard(alias)
        elif update.accepted and (update.alert or alias in self._undisclosed):
            # Never intentionally delay a still valid sample past expiry.
            last_fresh = event.sample_ms + self._specs[alias].ttl_ms - 1
            self._undisclosed.add(alias)
            self._due.setdefault(alias, min(at + self._merge, last_fresh))
        return update.status

    def arrive(self, event):
        if type(event) is _MeterQuestion:
            # The consumer owns the catalogue, even for input queued before
            # construction. Never reconstruct this marker from a string or key.
            related = bool(self._warnings.ranges and bound_input(event.value, self._specs))
            cls = _Watch if related else _OwnerChat
            event = cls(event.at, "control" if related else "chat", event.key,
                        event.seq, event.value, event.issued)
        # A temporary grant can expire before a later resume reaches this thread.
        self.state.expire(event.at)
        if "case" not in self.state.allowed:
            self._due.clear()
            self._undisclosed.clear()
        if type(event) is DeviceEvent:
            self.admitted += 1
            status = self._receive(event)
            self._warnings.observe(event, status, self._allowed, self._merge)
            if self.capture:
                self.events.append(asdict(event))
                self._device_status.append([self.admitted, status])
            self.log(event.at, "device", status)
        else:
            if "case" not in self.state.allowed:
                self._warnings.restrict(self._allowed)
            super().arrive(event)
        self._warnings.restrict(self._allowed)
        if "case" not in self.state.allowed:
            self._due.clear()  # Even if a resume follows immediately.
            self._undisclosed.clear()

    def _handle_control(self, event):
        if type(event) is not _Watch:
            return super()._handle_control(event)
        if self.capture:
            self._watch_rows.append(self.admitted)
        text = (self._configure(event.value) if _WATCH.fullmatch(event.value)
                else self._warnings.change(event.value, self._allowed))
        self.log(event.at, "control", text)
        return True

    def read_kind(self, question):
        return super().read_kind(question) or meter_read(question)

    def affects_read(self, intent, event):
        if intent.startswith(_PREFIX):
            return (event.source == "control" or type(event) is DeviceEvent
                    and event.key == self._aliases.get(intent[len(_PREFIX):]))
        if intent == "meter_settings":
            return event.source == "control"
        return super().affects_read(intent, event)

    def _answer(self, event, token, at):
        # MeterState.current advances the device clock. A speculative read here
        # might invalidate earlier queued samples beyond dispatch's 8-row prefix.
        if token.startswith(_PREFIX) or token == "meter_settings":
            return None
        return super()._answer(event, token, at)

    def _visible(self, alias, reading):
        spec = self._specs[alias]
        low = "偏低，当前为" if reading.value <= spec.low else "为"
        return f"{spec.name}，{spec.field}{low}{reading.value}{spec.unit}，采样于 {reading.sample_ms} ms。"

    def commit_reads(self, answers, started, at):
        covered, early = [], []
        for i, (_, intent) in enumerate(self.reads):
            if intent == "meter_settings":
                answers[i] = self._setting()
            if intent.startswith(_PREFIX):
                name = intent[len(_PREFIX):]
                alias = self._aliases.get(name)
                reading = self._meters.current(alias, at) if alias else None
                answers[i] = self._visible(alias, reading) if reading else f"{name}，当前读数未知。"
                if reading and alias in self._warnings.pending:
                    early.append(alias)
                if reading and reading.value <= self._specs[alias].low:
                    covered.append(alias)
        super().commit_reads(answers, started, at)
        for alias in early:
            self._warnings.cover(alias)
        for alias in covered:  # Only the acknowledged answer covers this low episode.
            self._due.pop(alias, None)
            self._undisclosed.discard(alias)

    def flush_before_reads(self, at, waiting):
        waiting = tuple(waiting)
        self._asking = {self._aliases.get(token[len(_PREFIX):]) for _, token in waiting
                        if token.startswith(_PREFIX)}
        try:
            super().flush_before_reads(at, waiting)
        finally:
            self._asking.clear()

    def timer(self):
        parent = super().timer()
        device = min((*self._due.values(), *self._warnings.pending.values()), default=None)
        if parent is None or device is None:
            return device if parent is None else parent
        return min(parent, device)

    def _backlog_delivery(self, at):
        super()._backlog_delivery(at)
        self._flush_readings(at, busy=True)
        self._flush_warnings(at, busy=True)

    def flush(self, at):
        super().flush(at)
        self._flush_readings(at)
        self._flush_warnings(at, busy=False)

    def _flush_warnings(self, at, *, busy):
        warnings = self._warnings
        for key, due in tuple(warnings.pending.items()):
            if at < due or key in self._asking:
                continue
            now = self._subject_boundary("device", key) if busy else self._snapshot(at)
            if now is None:
                if busy:
                    continue
                return
            reading = self._meters.current(key, now)
            if reading is None:
                # A new, accepted sample may provide a fresh chance.
                warnings.pending.pop(key)
                continue
            limit = warnings.limits[key]
            spec = self._specs[key]
            if (not self._allowed(key) or not spec.low < reading.value <= limit
                    or not warnings.permitted(key, "push", limit, reading)):
                warnings.cover(key)
                continue
            if warnings.gate is not None:
                now = self._subject_boundary("device", key)
                if now is None:
                    continue
                if self._meters.current(key, now) != reading:
                    warnings.pending.pop(key)
                    continue
            text = (f"个人预警 · {spec.name}，{spec.field}为 {reading.value} {spec.unit}，"
                    f"已到预警线 {limit} {spec.unit}。采样于 {reading.sample_ms} ms。")
            self.log(now, "push", text)
            warnings.cover(key)
            self.out["notifications"].append(dict(at=now, key="device/"+key,
                                                  text=text, display=text, route="warning"))

    def _flush_readings(self, at, *, busy=False):
        for alias, due in sorted(self._due.items(), key=lambda item: item[1]):
            if at < due or alias in self._asking:
                continue
            now = self._subject_boundary("device", alias) if busy else self._snapshot(at)
            if now is None:
                if busy:
                    continue
                return
            self._due.pop(alias)
            if not self._allowed(alias):
                self._undisclosed.discard(alias)
                continue
            reading = self._meters.current(alias, now)
            if reading and reading.value <= self._specs[alias].low:
                text = self._visible(alias, reading)
                self.log(now, "push", text)
                self._undisclosed.discard(alias)
                self.out["notifications"].append(dict(at=now, key="device/"+alias,
                                                      text=text, display=text, route="device"))
