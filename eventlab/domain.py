"""Ordered source observations and a small, explicit notification policy."""

import math
import re
from dataclasses import dataclass

SOURCES = {"screen", "organizer", "group", "inbox", "probe", "control", "chat"}
LOCATIONS = {"南门", "北门", "东门", "西门"}
RULES = {
    "只提醒地点变更": {"gate"},
    "只提醒设备异常": {"case"},
    "只提醒直接提到我的消息": {"inbox"},
    "暂停所有提醒": set(),
    "恢复全部提醒": {"gate", "case", "inbox", "digest", "watch"},
}
VERIFY = "集合地点有冲突，请核实"
MAX_GAP_MS = 100  # Fixture cadence is 40 ms. Not a hardware specification.
HOT = "样品箱温度持续高于演示阈值"


@dataclass(frozen=True)
class Event:
    at: int
    source: str
    key: str
    seq: int
    value: str
    issued: int | None = None

    def __post_init__(self):
        if self.issued is None:
            object.__setattr__(self, "issued", self.at)
        if not all(type(v) is int for v in (self.at, self.seq, self.issued)):
            raise ValueError("expected integer timestamp and sequence")
        if self.at < 0 or self.issued > self.at or self.seq < 1:
            raise ValueError("invalid arrival, sequence or future issue time")
        if self.source not in SOURCES or not re.fullmatch(r"[a-z0-9_-]{1,64}", self.key):
            raise ValueError("invalid source or key")
        if not isinstance(self.value, str) or not 1 <= len(self.value) <= 2000:
            raise ValueError("expected nonempty text of up to 2000 characters")
        if self.source in ("screen", "organizer"):
            if self.key != "gate" or self.value not in LOCATIONS | {"取消"}:
                raise ValueError("malformed location update")
        if self.source == "probe" and (self.key != "case" or not math.isfinite(float(self.value))):
            raise ValueError("expected a finite sample")
        if self.source == "inbox" and self.key in ("gate", "case", "digest"):
            raise ValueError("reserved subject")

    @property
    def identity(self):
        return self.source, self.key, self.seq


@dataclass(frozen=True)
class Card:
    key: str
    text: str
    category: str
    generation: int
    start: int


def watch_command(text):
    text = text.strip().rstrip("。！!")
    if text == "取消群聊关注":
        return ""
    match = re.fullmatch(r"请?关注群里关于([^，。！？\n]{1,24})的请求", text)
    return match[1] if match else None


def asks_for_action(text, topic):
    if not topic or topic.casefold() not in text.casefold():
        return False
    if re.search(r"无需|不用|不必|已完成|请忽略|取消请求", text):
        return False
    return bool(re.search(r"麻烦|请(?!假)|能否|能不能|帮忙|能帮|可以帮|谁能", text))


def parse_rule(text):
    """A deliberately closed grammar, applied only on the user's control channel."""
    text = text.strip().rstrip("。！!")
    for prefix in ("请", "帮我", "从现在起", "现在"):
        text = text.removeprefix(prefix).lstrip("，, ")
    duration = None
    match = re.fullmatch(r"接下来([1-9][0-9]{0,2})秒[，, ]*(.+)", text)
    if match:
        duration, text = int(match[1]) * 1000, match[2]
    if text in RULES:
        return text, duration
    return None


class State:
    """Trust comes from the adapter, never from a claim inside message text."""

    def __init__(self, global_revision=False):
        self.global_revision = global_revision
        self.watch = ""
        self.allowed = RULES["恢复全部提醒"]
        self.persistent = self.allowed
        self.expiry = None
        self.latest = {}
        self.cards = {}
        self.clock = 0
        self.place = None
        self.conflict_at = None
        self.run = 0
        self.hot = False
        self.digest = []
        self.digest_epoch = 0

    def _set(self, event, text, category, *, subject=None):
        key = subject or (event.key if category == "inbox" else category)
        if not text or category not in self.allowed:
            self.cards.pop(key, None)
            return None, "撤下" if not text else "按偏好静默"
        current = self.cards.get(key)
        if current and current.text == text:
            return None, "内容未变"
        self.clock += 1
        card = Card(key, text, category, self.clock, event.at)
        self.cards[key] = card
        return card, "核实" if text == VERIFY else "提醒"

    def _gate(self, e):
        prev = self.place
        if self.global_revision and prev and e.seq <= prev.seq:
            return None, "全局版本拒绝"
        if prev and e.source != prev.source:
            # Only for fixtures whose connectors share a comparable clock.
            if e.issued < prev.issued:
                return None, "跨来源旧记录"
            if e.issued == prev.issued and e.value != prev.value:
                self.conflict_at = e.issued
                return self._set(e, VERIFY, "gate")
        if self.conflict_at is not None and e.issued < self.conflict_at:
            return None, "早于待核实消息"
        self.place = e
        self.conflict_at = None
        text = "" if e.value == "取消" else "集合地点为" + e.value
        return self._set(e, text, "gate")

    def _allow(self, categories):
        self.allowed = categories
        self.cards = {k: c for k, c in self.cards.items() if c.category in categories}
        if "digest" not in categories:
            self.digest_epoch += 1
            self.digest.clear()

    def expire(self, at):
        if self.expiry is not None and at >= self.expiry:
            self.expiry = None
            self._allow(self.persistent)

    def apply(self, e):
        """Consume an arrival and return a newly eligible card plus a trace reason."""
        self.expire(e.at)
        if e.source == "chat":
            return None, "对话"
        watch = watch_command(e.value) if e.source == "control" else None
        if e.source == "control" and watch is None and not parse_rule(e.value):
            return None, "规则未识别，保留原设置"
        channel = e.source, e.key
        prev = self.latest.get(channel)
        if prev and e.seq < prev.seq:
            return None, "同源乱序"
        if prev and e.seq == prev.seq:
            if e.value == prev.value:
                return None, "重复投递"
            if e.source in {"screen", "organizer"}:
                self.conflict_at = max(e.issued, prev.issued)
                return self._set(e, VERIFY, "gate")
            return None, "同版本冲突，保留原记录"
        self.latest[channel] = e
        if e.source == "control":
            if watch is not None:
                self.watch = watch
                self.cards = {k: c for k, c in self.cards.items()
                              if c.category != "watch" or asks_for_action(c.text, self.watch)}
                return None, "关注词已更新" if watch else "关注词已取消"
            name, duration = parse_rule(e.value)
            self._allow(RULES[name])
            self.expiry = None if duration is None else e.at + duration
            if duration is None:
                self.persistent = self.allowed
            reason = "规则已生效"
            if self.expiry is not None:
                reason += f"（至 {self.expiry} ms）"
            return None, reason
        if e.source in {"screen", "organizer"}:
            return self._gate(e)
        if e.source == "group":
            subject = "group/" + e.key
            if e.value.startswith("@我 "):
                return self._set(e, e.value, "inbox", subject=subject)
            if asks_for_action(e.value, self.watch):
                return self._set(e, e.value, "watch", subject=subject)
            self.cards.pop(subject, None)
            if e.key == "gate" and e.value in LOCATIONS:
                if self.place and e.issued < self.place.issued:
                    return None, "过时转述"
                if self.place and e.value == self.place.value:
                    return None, "转述已知信息"
                self.conflict_at = max(self.conflict_at or e.issued, e.issued)
                return self._set(e, VERIFY, "gate")
            if "digest" in self.allowed:
                self.digest.append(e)
                return None, "稍后汇总"
            return None, "静默记录"
        if e.source == "inbox":
            text = e.value if e.value.startswith("@我 ") else ""
            return self._set(e, text, "inbox")
        if e.source == "probe":
            reading = float(e.value)
            if prev and (e.at - prev.at > MAX_GAP_MS or e.issued - prev.issued > MAX_GAP_MS):
                self.run, self.hot = 0, False
                self.cards.pop("case", None)
            if e.at - e.issued > MAX_GAP_MS:
                self.run = 0
                return None, "探头样本过旧"
            self.run = self.run + 1 if reading >= 32 else 0
            if self.run >= 3 and not self.hot:
                self.hot = True
                return self._set(e, HOT, "case")
            if self.hot and reading <= 29:
                self.hot = False
                return self._set(e, "", "case")
            return None, "静默记录"
        raise ValueError("unknown event")

    def current(self, card):
        return self.cards.get(card.key) == card

    def fresh_sample(self, at):
        last = self.latest.get(("probe", "case"))
        return last is not None and 0 <= at - last.issued <= MAX_GAP_MS

    def context(self, question="", at=None):
        """Use only relevant fields for the two structured status questions."""
        if self.conflict_at is not None:
            location = VERIFY
        elif self.place and self.place.value != "取消":
            location = "集合地点为" + self.place.value
        else:
            location = "地点尚未确认"
        probe = self.latest.get(("probe", "case"))
        temperature = "未收到探头数据" if not probe else (
            HOT if self.hot else "样品箱尚无持续异常"
        )
        if at is not None and probe and not self.fresh_sample(at):
            temperature = "探头数据已过期，当前温度未知"
        gate_only = any(word in question for word in ("门", "地点", "集合"))
        case_only = any(word in question for word in ("探头", "样品箱", "温度"))
        if gate_only and not case_only:
            return location + "。"
        if case_only and not gate_only:
            return temperature + "。"
        return location + "。" + temperature + "。"
