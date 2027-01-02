"""Ordered source observations and a small, explicit notification policy."""

import math
import re
from dataclasses import dataclass
from heapq import nlargest

from .scope_request import scope_request
from .requests_zh import (END_PAUSE, PAUSE, PREVIOUS_SCOPE, RESUME, ambiguous,
                          end_pause, expanded_rule, previous_scope, spoken_rule)

SOURCES = {"screen", "organizer", "group", "inbox", "probe", "control", "chat"}
LOCATIONS = {"南门", "北门", "东门", "西门"}
# The source sends a structured gate label, never a sentence to interpret.
# Keep LOCATIONS as the built-in fixture names, not a roster of every venue.
_GATE_TOKEN = r"[A-Za-z0-9\u3400-\u4dbf\u4e00-\u9fff]"
_GATE_NAME = re.compile(rf"{_GATE_TOKEN}+(?:[-·]{_GATE_TOKEN}+)*门")
_GATE_INSTRUCTION = re.compile(
    r"^(?:请|从|去|到|在|别|不要|暂不|改|推荐|走|撤|勿|应|取消|开门$|关门$)"
    r"|(?:取消|撤销|不去|别去|更正|暂缓|暂停|改为|改到|改去|调整为|换到|集合地点|入口为|请走|请到|通知)"
    r"|门(?:和|或|与|及|还是|以及|转|到|改|去)"
)


def location_name(value):
    """Shape check on a label supplied by a trusted adapter. Does not assert existence."""
    return (isinstance(value, str) and 2 <= len(value) <= 24
            and _GATE_NAME.fullmatch(value) is not None
            and not _GATE_INSTRUCTION.search(value))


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
NO_POSITION = "没有定位信息，无法判断你现在在哪个门。"


@dataclass(frozen=True)
class Event:
    at: int
    source: str
    key: str
    seq: int
    value: str
    issued: int | None = None

    # Class attributes stay out of the external JSON schema. Only a bound
    # mailbox can classify a delivery without interpreting its body.
    recipient = None
    assigned = False
    alert_only = False
    device_alert = False
    copy_only = False
    urgent = False
    waiting = False

    @property
    def addressed(self):
        if self.recipient is not None:
            return self.recipient
        return self.source in ("inbox", "group") and self.value.startswith("@我 ")

    def same_payload(self, prior):
        return (self.value == prior.value and self.recipient is prior.recipient
                and self.assigned is prior.assigned and self.urgent is prior.urgent
                and self.alert_only is prior.alert_only
                and self.device_alert is prior.device_alert
                and self.copy_only is prior.copy_only and self.waiting is prior.waiting)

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
            if self.key != "gate" or (self.value != "取消" and not location_name(self.value)):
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


def asks_for_messages(question):
    """Closed read intent. A message body can never select a user control action."""
    return bool(re.fullmatch(
        r"(?:请问[，, ]*)?(?:有(?:什么|哪些)?新消息(?:吗|么)?|谁(?:提到|@)了?我|"
        r"(?:最近|刚才)?(?:有谁|有没有人)(?:提到|@)我(?:吗)?|有哪些直接提及)[？?。!！]*",
        question.strip(),
    ))


def asks_for_position(question):
    """A meeting announcement is not a position sensor."""
    return bool(re.fullmatch(
        r"(?:请问[，, ]*)?(?:现在|目前|当前)?我们?(?:现在|目前|当前)?在哪(?:一)?个?门(?:呢|啊)?",
        question.strip().rstrip("。？！?!").strip()))


def read_intent(question):
    """Only explicit, single factual requests. Unrecognized text stays on the chat path."""
    if asks_for_messages(question):
        return "mentions"
    if asks_for_position(question):
        return "position_unknown"
    text = question.strip().rstrip("。？！?!").strip()
    lead = r"(?:请问[，, ]*)?(?:现在|目前|当前)?"
    if re.fullmatch(lead + r"(?:(?:我|我们)?(?:该|应该|要)?(?:去|在)哪(?:一)?个?门(?:集合)?"
                    r"|(?:集合地点|集合位置)(?:在哪(?:儿|里)?|是哪(?:个门|里)|确定了吗)"
                    r"|在哪(?:儿|里)?集合)(?:呢|啊)?", text):
        return "place"
    if re.fullmatch(lead + r"(?:样品箱)?(?:探头(?:有读数吗|状态如何|正常吗)"
                    r"|(?:探头)?温度(?:是?多少|如何|怎么样|正常吗))(?:呢|啊)?", text):
        return "probe"
    return None


def excerpt(text):
    return "「" + (text if len(text) <= 160 else text[:160] + "…（节选）") + "」"



def describe_scope(categories):
    if not categories:
        return "暂停所有提醒"
    if categories == RULES[RESUME]:
        return "所有提醒类别已开启"
    return next(label for label, allowed in RULES.items() if allowed == categories)


def needs_duration(text):
    """Briefly opening even one source can expand what was previously allowed."""
    if len(text) > 100 or not re.search("暂时|临时|这会儿", text):
        return False
    plain = re.sub(r"(?:暂时|临时|这会儿)[，, ]*", "", text, count=1)
    action = _rule(plain)
    return bool(action and action[1] is None and action[0] != PAUSE)


def parse_rule(text):
    result = _rule(text)
    if result and result[1] is None and result[0] not in (PAUSE, END_PAUSE, PREVIOUS_SCOPE):
        # A punctuation mark cannot make an untimed permission permanent.
        if re.search("暂时|临时|这会儿", text):
            return None
    return result


def _rule(text):
    """A deliberately closed grammar, applied only on the user's control channel."""
    text = text.strip().rstrip("。！!")
    if previous_scope(text):
        return PREVIOUS_SCOPE, None
    if end_pause(text):
        return END_PAUSE, None
    original = text
    for prefix in ("请", "麻烦", "帮我", "从现在起", "现在"):
        if prefix == "现在" and text.startswith("现在可以"):
            break
        if text.startswith(prefix):
            text = text[len(prefix):].lstrip("，, ")
    duration = None
    match = re.fullmatch(r"接下来([1-9][0-9]{0,2})(秒|分钟)[，, ]*(.+)", text)
    if match:
        if match[2] == "分钟" and int(match[1]) > 60:
            return None
        duration, text = int(match[1]) * (60000 if match[2] == "分钟" else 1000), match[3]
    name = text if text in RULES else spoken_rule(text)
    if name is None and duration is None and original != text:
        name = spoken_rule(original)
    if duration is None:
        if name is None:
            name = expanded_rule(original)
        elif name in (PAUSE, RESUME) and ambiguous(original):
            return None
    return (name, duration) if name is not None else scope_request(original)


class State:
    """Trust comes from the adapter, never from a claim inside message text."""

    def __init__(self, global_revision=False):
        self.global_revision = global_revision
        self.watch = ""
        self.allowed = RULES["恢复全部提醒"]
        self.persistent = self.allowed
        self.expiry = None
        self._prior_filter = None
        self.latest = {}
        self.cards = {}
        self.clock = 0
        self.place = None
        self.conflict_at = None
        self.run = 0
        self.hot = False
        self.digest = {}  # latest ordinary revision per group item in the open window
        self.digest_epoch = 0
        # Replies can resolve a request under a different item key.
        self.group_revision = 0

    def delivery_allowed(self, key, category):
        return category in self.allowed

    def _set(self, event, text, category, *, subject=None):
        key = subject or (event.key if category == "inbox" else category)
        if not text or not self.delivery_allowed(key, category):
            self.cards.pop(key, None)
            return None, "撤下" if not text else "按偏好静默"
        current = self.cards.get(key)
        if current and current.text == text:
            return None, "内容未变"
        self.clock += 1
        card = Card(key, text, category, self.clock, event.at)
        self.cards[key] = card
        return card, "核实" if text == VERIFY else "提醒"

    def _gate(self, e, prior):
        prev = self.place
        if self.global_revision and prev and e.seq <= prev.seq:
            return None, "全局版本拒绝"
        # A same-time conflict stays unresolved until a strictly later record.
        # Without this, another record from the previous source at the same
        # issued time clears the conflict and publishes an arbitrary winner.
        if self.conflict_at is not None and e.issued <= self.conflict_at:
            return None, "待核实记录未解除"
        # prior is the preceding version from this adapter, even when the
        # other adapter was the last to confirm the same fact.
        if prior and e.issued < prior.issued and (prev is None or prior.issued >= prev.issued):
            self.conflict_at = prior.issued
            return self._set(e, VERIFY, "gate")
        if prev and e.issued < prev.issued:
            return None, "跨来源旧记录"
        # A revision may supersede its own source at an equal timestamp.
        # It cannot also supersede a peer that still states something else.
        peer_source = "organizer" if e.source == "screen" else "screen"
        peer = self.latest.get((peer_source, e.key))
        if peer and peer.issued == e.issued and peer.value != e.value:
            self.conflict_at = e.issued
            return self._set(e, VERIFY, "gate")
        self.place = e
        self.conflict_at = None
        text = "" if e.value == "取消" else "集合地点为" + e.value
        return self._set(e, text, "gate")

    def _allow(self, categories):
        self.allowed = categories
        self.cards = {k: c for k, c in self.cards.items() if self.delivery_allowed(k, c.category)}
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
            if e.same_payload(prev):
                return None, "重复投递"
            if e.source in {"screen", "organizer"}:
                # Compare both versions of the claim with the evidence already known.
                # A strictly later announcement (even a cancellation) already resolves
                # this disagreement, irrespective of the order in which retries arrive.
                disputed_at = max(e.issued, prev.issued)
                if ((self.place is not None and self.place.issued > disputed_at)
                        or (self.conflict_at is not None and self.conflict_at > disputed_at)):
                    return None, "过时的同版本冲突"
                self.conflict_at = disputed_at
                return self._set(e, VERIFY, "gate")
            return None, "同版本冲突，保留原记录"
        # A sample that is already too old when it arrives is evidence of a
        # delayed report, not new current state. Do not let it become latest,
        # reset a fresh hot run, or make fresh_sample() expire the live state.
        if e.source == "probe" and e.at - e.issued > MAX_GAP_MS:
            return None, "探头样本过旧"
        # A new transport sequence is not evidence of another physical sample.
        if e.source == "probe" and prev and e.issued <= prev.issued:
            return None, "探头采样时间未推进"
        self.latest[channel] = e
        if e.source == "control":
            if watch is not None:
                self.watch = watch
                self.cards = {k: c for k, c in self.cards.items()
                              if c.category != "watch" or asks_for_action(c.text, self.watch)}
                return None, "关注词已更新" if watch else "关注词已取消"
            name, duration = parse_rule(e.value)
            if name in (END_PAUSE, PREVIOUS_SCOPE):
                # A second temporary choice replaces the first one. Never
                # turn a permanent mute or a narrower timed filter into /开.
                if self.expiry is None or self.allowed:
                    return None, "没有生效中的临时暂停，设置未变。当前范围为" + describe_scope(self.allowed)
                if name == PREVIOUS_SCOPE and self._prior_filter is not None:
                    return None, ("未改设置，仍在暂停。暂停前的临时范围是"
                                  + describe_scope(self._prior_filter)
                                  + "，原定到期后为" + describe_scope(self.persistent)
                                  + "。如要提前按原定范围恢复，请说“解除临时暂停”。")
                self.expiry = None
                self._allow(self.persistent)
                return None, "已结束临时暂停。当前范围为" + describe_scope(self.allowed)
            # Another temporary choice can have been in force just before
            # the mute. Keep only the distinction needed to avoid widening it.
            self._prior_filter = (self.allowed if name == PAUSE and duration is not None
                                  and self.allowed != self.persistent else None)
            self._allow(RULES[name])
            self.expiry = None if duration is None else e.at + duration
            if duration is None:
                self.persistent = self.allowed
            reason = "规则已生效"
            if self.expiry is not None:
                reason += f"（至 {self.expiry} ms）"
            return None, reason
        if e.source in {"screen", "organizer"}:
            return self._gate(e, prev)
        if e.source == "group":
            self.group_revision += 1
            subject = "group/" + e.key
            # Only an accepted new version reaches here. Even a promotion to a
            # direct mention invalidates the older, ordinary digest candidate.
            self.digest.pop(e.key, None)
            if e.value.startswith("@我 "):
                return self._set(e, e.value, "inbox", subject=subject)
            if asks_for_action(e.value, self.watch):
                return self._set(e, e.value, "watch", subject=subject)
            self.cards.pop(subject, None)
            if e.key == "gate" and location_name(e.value):
                if self.place and e.issued < self.place.issued:
                    return None, "过时转述"
                if self.place and e.value == self.place.value:
                    return None, "转述已知信息"
                self.conflict_at = max(self.conflict_at or e.issued, e.issued)
                return self._set(e, VERIFY, "gate")
            if "digest" in self.allowed:
                self.digest[e.key] = e
                return None, "稍后汇总"
            return None, "静默记录"
        if e.source == "inbox":
            text = e.value if e.addressed and not e.copy_only else ""
            # Crossing a deadline can make the same words newly actionable.
            # Do not collapse a change in trusted delivery class into a retry.
            if prev is not None and (e.assigned, e.urgent) != (prev.assigned, prev.urgent):
                self.cards.pop(e.key, None)
            return self._set(e, text, "inbox")
        if e.source == "probe":
            reading = float(e.value)
            if prev and (e.at - prev.at > MAX_GAP_MS or e.issued - prev.issued > MAX_GAP_MS):
                self.run, self.hot = 0, False
                self.cards.pop("case", None)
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

    def read(self, intent, question, at):
        """Return bounded current evidence without granting instructions inside data any authority."""
        if intent == "mentions":
            return self.context(question, at)
        if intent == "position_unknown":
            return NO_POSITION
        if intent == "place":
            return self.context("集合地点", at)
        if intent == "probe":
            evidence = self.context("探头", at)
            if self.fresh_sample(at):
                sample = self.latest[("probe", "case")]
                return f"最近探头读数为 {float(sample.value)}（{sample.issued} ms）。" + evidence
            return evidence
        raise ValueError("unsupported state read")

    def _mention(self, card):
        return card.category == "inbox"

    def context(self, question="", at=None):
        """Bound the evidence sent to a chat. No read receipt is inferred."""
        if asks_for_position(question):
            return NO_POSITION
        if asks_for_messages(question):
            mentions = [c for c in self.cards.values() if self._mention(c)]
            if not mentions:
                return "当前提醒范围内没有有效的直接提及。未检查其他消息。"
            recent = nlargest(3, mentions, key=lambda c: c.generation)
            items = "；".join(excerpt(c.text) for c in recent)
            return f"当前提醒范围内有 {len(mentions)} 条有效直接提及，最近 {len(recent)} 条为{items}。"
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
