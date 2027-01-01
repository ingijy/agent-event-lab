"""Bind named low-water sensors to a personal session. No polling or worker threads."""
from dataclasses import InitVar, asdict, dataclass
from itertools import chain, count
import re

from .domain import Event
from .early import WarningScope, Warnings
from .choices import PendingChoice, offer
from .warning_text import is_warning_request
from .level_intent import Revision, LIFETIME, NO_OFFER, bound_input, candidate, complete, reply_kind, resolve, short_reply
from .recovery import RecoveryState
from .topic_intent import COMMANDS, FORM
from .task_request import task_term
from .work import direct as work_command
from .owner import _OwnerChat, ONCE_TEXT
from .questions import numbered_edit
from .ingress import LiveInbox
from .owner import METER_PREFIX as _PREFIX, OwnerInput, meter_read
from .session import Session, WorkOptions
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


@dataclass(frozen=True, kw_only=True)
class _Watch(Event):
    """Only MeterOwner may tag an individual setting."""
    stamp: InitVar[int] = 0

    def __post_init__(self, stamp):
        super().__post_init__()
        object.__setattr__(self, "stamp", stamp)


_WATCH = re.compile(r"(?:(?:只关注设备|改为关注设备) (.+)|关闭设备关注|恢复设备关注)")


@dataclass(frozen=True, kw_only=True)
class _MeterQuestion(_OwnerChat):
    """Only the authenticated meter port can defer binding until admission."""
    stamp: InitVar[int] = 0

    def __post_init__(self, stamp):
        super().__post_init__()
        object.__setattr__(self, "stamp", stamp)


class MeterOwner(OwnerInput):
    """Use the existing ordered personal stream, with optional local controls."""
    def _prompt(self, seq):
        # Snapshot before a producer can wait for capacity. An offer
        # published later in the same millisecond must never authorize a reply.
        with self.box._lock:
            prompt = getattr(self.box, "_meter_next", {}).get(self.key)
        return prompt if prompt and prompt[0] == seq else None

    def _short_reply(self, seq, value):
        prompt = self._prompt(seq)
        if (prompt is None or isinstance(prompt[2], PendingChoice) or reply_kind(value)
                or work_command(value) or task_term(value) or value in COMMANDS
                or FORM.fullmatch(value) or RecoveryState.recognizes(value)):
            return None
        return short_reply(value, *prompt[1:])

    def _question(self, seq, value, issued):
        # Stamp before admission or any queue wait, even if the target
        # will only become known when the consumer resolves the question.
        scope = getattr(self.box, "_warning_scope", None)
        stamp = scope.stamp() if scope is not None else 0
        # Ordinary commands and single-use mail lookups were already routed.
        if not numbered_edit(value) and not meter_read(value) and not value.startswith(ONCE_TEXT):
            if reply_kind(value):
                text = value if self._prompt(seq) else NO_OFFER
                return _Watch(self.box.clock(), "control", self.key, seq, text, issued, stamp=stamp)
            if _WATCH.fullmatch(value) or is_warning_request(value):
                return _Watch(self.box.clock(), "control", self.key, seq, value, issued, stamp=stamp)
            if answer := self._short_reply(seq, value):
                return _Watch(self.box.clock(), "control", self.key, seq, answer, issued, stamp=stamp)
            if candidate(value):
                return _MeterQuestion(self.box.clock(), "chat", self.key, seq, value, issued, stamp=stamp)
        return super()._question(seq, value, issued)


@dataclass(frozen=True, slots=True)
class _PendingLow:
    at: int
    first: DeviceEvent | None = None



class MeterSession(Session):
    """Call open on the trusted host in order. Hand each source only its port.

    For each opted-in alias, warning_ranges[alias] = (min, max) allows the
    authenticated MeterOwner to choose a supplemental threshold. The optional
    synchronous warning_gate(alias, operation, limit, reading) must return True
    for each set, show and push. No I/O, re-entry or waiting in this callback.
    Keep it separate from the host's original low alert and read permissions.
    If a renewal must invalidate earlier requests, use allow_warning_edits()
    on each change as well. A gate alone cannot see gaps between checks.
    warning_choices=True also offers neutral, explicitly selectable alternatives
    for otherwise unresolved owner requests. It never commits a guess.

    urgent_low is a list or tuple of host-registered aliases. For these
    aliases only, original low alarms become due at admission. A superseding
    low can carry the still-fresh first sample as history. Personal warnings
    keep their own merge window. No notification bypasses the write boundary.
    """
    _requires_meter = True
    _local_turns = Session._local_turns + (_Watch,)

    def __init__(self, box: LiveInbox, specs: dict[str, MeterSpec], *, merge_ms=30,
                 warning_ranges=None, warning_gate=None, urgent_low=(),
                 warning_choices=False, **options):
        if not (isinstance(box, LiveInbox) or type(box) is Playback) or (self._requires_meter and not specs):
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
        if type(warning_choices) is not bool or warning_choices and not self._warnings.ranges:
            raise ValueError("补充选项需要预警范围和明确开关。")
        self._warning_choices = warning_choices
        self._warning_options = None
        self._warning_scope = WarningScope(self.capture)
        self._level_followup = {}
        self._reply_labels = frozenset(x for k, s in self._specs.items() for x in (k, s.name))
        self._watch_rows = []
        self._device_status = []
        self._aliases = {s.name: k for k, s in specs.items()}
        if len(self._aliases) != len(specs):
            raise ValueError("同一会话设备显示名不能重名")
        self._generations = {k: count(1) for k in specs}
        self._watch = None  # None = all, "" = none. The global scope always wins.
        self._merge = merge_ms
        if (type(urgent_low) not in (tuple, list) or len(urgent_low) > len(self._specs)
                or any(type(k) is not str or k not in self._specs for k in urgent_low)
                or len(set(urgent_low)) != len(urgent_low)):
            raise ValueError("即时低值告警须逐项登记设备代号，不能重复")
        self._urgent_low = frozenset(urgent_low)
        self._due = {}
        # The sensor latch records a low episode, not a successful delivery.
        # Losing freshness or a connection cancels its deadline. Only a new,
        # accepted sample may schedule another attempt in the same episode.
        self._undisclosed = set()
        self._asking = set()
        if isinstance(box, LiveInbox) and self._warnings.ranges:
            box._warning_scope = self._warning_scope

    def allow_warning_edits(self, alias, enabled):
        """Trusted host only. Notify every change, including short outages.

        Closing expires drafts, pending questions and queued operations for
        this point. Reopening requires a fresh instruction. Neither changes
        the base alarm, a committed limit, push access or warning_gate.
        """
        if (not isinstance(self.source, LiveInbox) or type(alias) is not str
                or alias not in self._warnings.ranges or type(enabled) is not bool):
            raise ValueError("请指定已开放个人预警的设备代号和是否允许本人查看与设置。")
        self._warning_scope.change(alias, enabled)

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
        elif update.status == "stale" and alias in self._due:
            # A conflicting retry of the first sample can arrive after a
            # newer low. It cannot invalidate that newer reading.
            pending = self._due[alias]
            first = pending.first
            if (first and (gen, event.seq) == (first.generation, first.seq)
                    and (event.sample_ms, event.value) != (first.sample_ms, first.value)):
                self._due[alias] = _PendingLow(pending.at)
        elif update.accepted and (event.value > self._specs[alias].low or not self._allowed(alias)):
            self._due.pop(alias, None)
            self._undisclosed.discard(alias)
        elif update.accepted and (update.alert or alias in self._undisclosed):
            # Never intentionally delay a still valid sample past expiry.
            last_fresh = event.sample_ms + self._specs[alias].ttl_ms - 1
            self._undisclosed.add(alias)
            if alias not in self._due:
                immediate = alias in self._urgent_low
                due = at if immediate else min(at + self._merge, last_fresh)
                # Keep evidence on the same object as the deadline. Closing,
                # revoking, covering or superseding the episode removes both.
                self._due[alias] = _PendingLow(due, event if immediate and update.alert else None)
        return update.status

    def _set_followup(self, key, slot=None):
        if slot is None:
            if self._level_followup.pop(key, None) is None:
                return
        else:
            self._level_followup[key] = slot
        if isinstance(self.source, LiveInbox):
            with self.source._lock:
                if slot is None:
                    self.source._meter_next.pop(key, None)
                else:
                    if not hasattr(self.source, "_meter_next"):
                        self.source._meter_next = {}
                    seq, _, gap, _ = slot
                    spec = self._specs.get(gap.point)
                    measure = (spec.field, spec.unit) if spec else None
                    if isinstance(gap, (Revision, PendingChoice)):
                        measure = gap
                    self.source._meter_next[key] = (seq, self._reply_labels, measure)

    def arrive(self, event):
        if type(event) is _MeterQuestion:
            # The consumer owns the catalogue, even for input queued before
            # construction. Never reconstruct this marker from a string or key.
            related = bool(self._warnings.ranges and bound_input(event.value, self._specs))
            cls = _Watch if related else _OwnerChat
            event = cls(event.at, "control" if related else "chat", event.key,
                        event.seq, event.value, event.issued,
                        **({"stamp": event.stamp} if related else {}))
        if event.source in ("chat", "control") and type(event) is not _Watch:
            self._set_followup(event.key)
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
        previous = self._level_followup.get(event.key)
        self._set_followup(event.key)
        if _WATCH.fullmatch(event.value):
            self.log(event.at, "control", self._configure(event.value))
            return True
        proposal = None
        origin = event.stamp
        if reply_kind(event.value):
            gap = None
            if previous is not None and event.value != NO_OFFER:
                seq, start, field, origin = previous
                now, _ = self._input.read_boundary()
                if (event.seq == seq
                        and start <= event.issued <= event.at <= now < start + LIFETIME):
                    gap = field
            if (isinstance(gap, Revision) and
                    gap.number != self._warnings.revisions.get(gap.point)):
                gap = None
            if isinstance(gap, PendingChoice):
                decision = gap.select(event.value, self._warnings.revisions.get(gap.point, 0))
            else:
                decision = complete(gap, event.value, self._specs)
        else:
            decision = resolve(event.value, self._specs)
            if decision.proposal is None and decision.missing is None:
                proposal = offer(event.value, self.admitted, self._warnings,
                                 uncertain=decision.review if self._warning_choices else None)
        request = decision.proposal
        follow = proposal[1] if proposal else decision.missing
        point = request.alias if request else follow.point if follow else None
        withdrawing = bool(request and request.action == "clear" and not reply_kind(event.value))
        with self._warning_scope.lock:
            if not self._warning_scope.accepts(self.admitted, point, event.stamp, origin, withdrawing):
                text = "设置未变。该操作的权限已变动或暂停，请确认权限后重新说明。"
                follow = None
            elif proposal:
                text = proposal[0]
            else:
                before = self._warnings.revisions.get(point, 0)
                text = self._warnings.apply(decision, self._allowed)
                if request and request.action == "set":
                    after = self._warnings.revisions.get(point, 0)
                    if after > before:
                        follow = Revision(point, after)
        if self._warning_choices and isinstance(follow, PendingChoice):
            self._warning_options = event.seq, tuple(command for command, _ in follow.choices)
        try:
            self.log(event.at, "control", text)
        finally:
            self._warning_options = None
        if follow is not None:
            # Start only after receipt. A reply queued before the question was
            # written cannot select a device for a pending operation.
            now, pending = self._input.read_boundary()
            if not any(item.key == event.key and item.source in ("chat", "control") for item in pending):
                self._set_followup(event.key, (event.seq + 1, now, follow, origin))
        return True

    def emit(self, at, kind, label, text):
        # Supply UI actions from the exact same table used by select(). Never
        # parse visible text or trust commands suggested by a chat response.
        if kind == "control" and self._warning_options is not None:
            seq, options = self._warning_options
            self._warning_options = None
            return self._deliver(WorkOptions(at, kind, label, text, self.admitted, seq, options))
        return super().emit(at, kind, label, text)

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

    def _low_text(self, alias, reading, at, pending):
        text = self._visible(alias, reading)
        first = pending.first if pending else None
        spec = self._specs[alias]
        if (not first or first.generation != reading.generation
                or not 0 <= at - first.sample_ms < spec.ttl_ms
                or reading.value > spec.low or not self._allowed(alias)):
            return text
        # The normal receipt already names the first value and sample time.
        if first.seq == reading.seq:
            return text
        return text + f"本段首个低值为{first.value}{spec.unit}，采样于 {first.sample_ms} ms。"

    def commit_reads(self, answers, started, at):
        covered, early = [], []
        for i, (_, intent) in enumerate(self.reads):
            if not self._specs and (intent == "meter_settings" or intent.startswith(_PREFIX)):
                answers[i] = "本机未登记设备。"
                continue
            if intent == "meter_settings":
                answers[i] = self._setting()
            if intent.startswith(_PREFIX):
                name = intent[len(_PREFIX):]
                alias = self._aliases.get(name)
                reading = self._meters.current(alias, at) if alias else None
                answers[i] = (self._low_text(alias, reading, at, self._due.get(alias))
                              if reading else f"{name}，当前读数未知。")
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
        device = min(chain((p.at for p in self._due.values()), self._warnings.pending.values()), default=None)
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
        for alias, pending in sorted(self._due.items(), key=lambda item: item[1].at):
            if at < pending.at or alias in self._asking:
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
                text = self._low_text(alias, reading, now, pending)
                self.log(now, "push", text)
                self._undisclosed.discard(alias)
                self.out["notifications"].append(dict(at=now, key="device/"+alias,
                                                      text=text, display=text, route="device"))
