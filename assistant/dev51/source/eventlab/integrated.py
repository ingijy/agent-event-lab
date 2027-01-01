"""One live EventHub, owner sequence, scheduler and receiver. No wire-level commands."""
from dataclasses import dataclass
from types import MappingProxyType

from .comparison_work import COMMANDS as COMPARISONS, ComparisonWork
from .devices import MeterOwner, MeterSession, _Watch, _WATCH
from .domain import parse_rule
from .hub import EventHub
from .level_intent import bound_input, names_point, reply_kind
from .owner import meter_read, user_turn
from .questions import numbered_edit
from .reading_intent import fact_request
from .spoken_mail import once_term, unclear_read
from .task_request import task_term
from .topic_intent import COMMANDS, FORM, QUOTE, TopicNames
from .topics import FocusOwner, FocusSession
from .warning_text import is_warning_request
from .watch_preferences import WatchPreferences
from .work import direct as work_command

_SHARED = ("关闭设备关注", "恢复设备关注")


@dataclass(frozen=True, kw_only=True, repr=False)
class _Keyboard(FocusOwner):
    """The delegate has no state or counter. Both paths use the very same ordered key."""
    _meter: MeterOwner
    _specs: MappingProxyType
    _editable: bool
    _names: TopicNames
    _captions: tuple
    _watches: tuple

    def _submit(self, seq, line, *, issued, timeout, body=None):
        opts = dict(issued=issued, timeout=timeout)
        # Keep the ordinary question and edit paths independent of MeterOwner._question.
        # Material under a multiline heading never becomes another keyboard event.
        if body is not None or line.startswith(("问 ", "改答 ")):
            return super()._submit(seq, line, body=body, **opts)
        if self.box.comparisons and line.partition(" ")[0] in COMPARISONS:
            return self.work(seq, line, **opts)
        scope, _, command = line.rstrip("。").partition(" ")
        if scope in ("本机", "测点") and command in _SHARED:
            endpoint = self._meter.post if scope == "本机" else self.work
            return endpoint(seq, command, **opts)
        if line.rstrip("。") in _SHARED:
            if not self._specs and self.box.device_watches:
                return self.work(seq, line.rstrip("。"), **opts)
            if self.box.device_watches:
                raise ValueError("本机和来源测点均已登记。请在指令前加“本机 ”或“测点 ”。")
            return self._meter.post(seq, line.rstrip("。"), **opts)

        kind, text = user_turn(line)
        if (kind == "control" or numbered_edit(text) or work_command(text) or task_term(text)
                or text in COMMANDS or FORM.fullmatch(text)
                or text.startswith(("查来信", "回查", "只查一次", "选词 ", "查待办 "))
                or once_term(text) is not None or unclear_read(text)):
            return super()._submit(seq, line, **opts)
        if _WATCH.fullmatch(text) or meter_read(text):
            return self._meter.post(seq, text, **opts)
        # Only a public, bound catalogue can claim a new meter request. Keep
        # measurement controls and quoted source topics in their own grammar.
        named = self._names.mask(text)
        # A generic setting or alert verb cannot silently claim a named
        # text source. Preserve explicit device controls and overlap checks.
        if (named != "" and not names_point(text, self._specs)
                and not reply_kind(text) and not text.startswith("预警 ")):
            return self.work(seq, text, **opts)
        follow = (self._editable and named == ""
                  and self._meter._short_reply(seq, text))
        if (not (follow or bound_input(text, self._specs))
                or WatchPreferences.is_control(text.rstrip("。"))
                or fact_request(text, self._captions, self._watches)
                or QUOTE.search(text) and named != ""):
            return super()._submit(seq, line, **opts)
        if (not reply_kind(text) and not text.startswith("预警 ")
                and named != ""):
            raise ValueError("来信来源与设备指向可能重叠。请使用“预警 设备代号 操作”或明确的关注指令。")
        if not self._editable and not is_warning_request(text):
            # Without ranges the native generic candidate would be an ordinary question.
            raise ValueError("宿主未开放个人预警。普通问题请用“问 ”开头。")
        return self._meter.post(seq, text, **opts)


class IntegratedSession(MeterSession, FocusSession):
    """Live only. Expose owner.submit solely to the authenticated person of this hub.

    Omit specs when the hub has no local meters. EventHub still requires a source.
    MeterSession consumes samples and binds the meter controls. All other
    events continue through FocusSession, WorkFirst and the shared Session.
    Both parents extend the return-address list, so preserve both additions.
    """
    _local_turns = tuple(dict.fromkeys(MeterSession._local_turns + FocusSession._local_turns))

    _requires_meter = False
    _work_class = ComparisonWork

    def __init__(self, hub, specs=None, *, owner_key="manual", **options):
        if not isinstance(hub, EventHub):
            raise TypeError("请绑定本人的实时 EventHub。")
        super().__init__(hub, {} if specs is None else specs, **options)
        self.owner = _Keyboard(
            hub, owner_key, _meter=MeterOwner(hub, owner_key),
            _specs=MappingProxyType(self._specs), _editable=bool(self._warnings.ranges),
            _names=self.topic_names, _captions=self.readings.captions,
            _watches=self.readings.watches)

    def _handle_control(self, event):
        if not self._specs:
            rule = parse_rule(event.value)
            if type(event) is _Watch or (rule and rule[0] == "只提醒设备异常"
                                         and not self.source.device_watches):
                self.log(event.at, "control", "本机未登记设备，设置未变。")
                return True
        return super()._handle_control(event)

    def offer_work(self, at, request, text, choices, *, label="事项建议"):
        if label == "可直接操作":
            text += "若是普通问题，请在原句前加“问 ”再提交，例如“问 一打是多少个？”。"
        return super().offer_work(at, request, text, choices, label=label)
