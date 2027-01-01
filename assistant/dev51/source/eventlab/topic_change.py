"""A topic edit is a single owner action. The model never supplies its authority."""
from dataclasses import dataclass
import re

from .session import Message, WorkOptions
from .topic_intent import _contains, _topic


Scope = tuple[tuple[str, str], ...]
LIMIT = 16


@dataclass(frozen=True)
class TopicSettings(Message):
    """Snapshot acknowledged by the owner receiver, valid for this live session only."""
    revision: int
    active: Scope


@dataclass(frozen=True)
class TopicClarification(Message):
    """Local request for the owner to select part of their own utterance."""
    answer_to: int
    source: str
    revision: int
    terms: tuple[str, ...]


@dataclass(frozen=True)
class Selection:
    key: str
    request: int
    at: int
    epoch: int
    revision: int
    source: str
    parts: tuple[str, str]

    def pick(self, event, now, epoch, revision):
        if (self.key != event.key or self.request >= event.seq
                or not self.at <= event.issued <= event.at <= now < self.at + 60_000
                or epoch != self.epoch or revision != self.revision):
            return None
        result = re.fullmatch(r"选词 +([1-9][0-9]{0,15}) *「([^「」]{2,64})」[。]?", event.value)
        if not result or int(result[1]) != self.request:
            return None
        term = result[2]
        if not _topic(term) or sum(term in part for part in self.parts) != 1:
            return None
        part = next(p for p in self.parts if term in p)
        if part.find(term) != part.rfind(term) or not _contains(part, term):
            return None
        return self.source, term


@dataclass(frozen=True)
class TopicOption:
    """An explicit alternative for a UI. Show the description alongside the command."""
    command: str
    description: str
    action: str
    source: str
    term: str
    old: str = ""


@dataclass(frozen=True)
class TopicOptions(WorkOptions):
    revision: int
    options: tuple[TopicOption, ...]


@dataclass(frozen=True)
class Proposal:
    key: str
    request: int
    at: int
    epoch: int
    revision: int
    before: Scope
    options: tuple[TopicOption, ...]
    simple: bool

    def selected(self, event, now, epoch, revision, topics):
        if (self.key != event.key or self.request >= event.seq
                or not self.at <= event.issued <= event.at <= now < self.at + 60_000
                or self.epoch != epoch or self.revision != revision or self.before != topics):
            return None
        text = event.value.removesuffix("。")
        return next((o for o in self.options if text == o.command), None)

    def message(self, admitted, neutral):
        prefix = "可选操作。" if neutral else "请核对建议。"
        scope = ("限本次会话，只匹配原词，不含时间、价格等其他条件。"
                 "如有附加条件请不要采用。未改设置，未读取原文。")
        commands = tuple(o.command for o in self.options)
        text = prefix + scope
        if self.simple:
            text += (f" {self.options[0].description}"
                     f" 一分钟内在同一入口下一句可输入 {commands[0]}。")
        else:
            text += " 请选择一项，一分钟内用同一入口回复。其他关注保留。"
            text += " ".join(f"{o.description} 可输入 {o.command} 。" for o in self.options)
        return TopicOptions(self.at, "notice", "关注待确认", text, admitted,
                            self.request, commands, self.revision, self.options)


def propose(event, at, epoch, revision, topics, action, pair, label):
    """Offer distinct effects. Never interpret a new term as permission to drop an old one."""
    source, term = pair
    same = tuple(t for s, t in topics if s == source)
    if action == "unfollow" and term not in same or action == "follow" and term in same:
        return None
    options = []
    simple = action == "unfollow" or not same
    if simple:
        if action == "follow" and len(topics) >= LIMIT:
            return None
        verb = "不再关注" if action == "unfollow" else "新增关注"
        options.append(TopicOption(f"采用关注 {event.seq}",
                                   f"{verb}{label}的「{term}」，其他关注保留。",
                                   action, source, term))
    else:
        if len(topics) < LIMIT:
            options.append(TopicOption(f"追加关注 {event.seq}",
                                       f"{label}新增「{term}」，原有 {len(same)} 项继续提醒。",
                                       "follow", source, term))
        for i, old in enumerate(same, 1):
            options.append(TopicOption(f"替换关注 {event.seq} {i}",
                                       f"{label}把「{old}」换成「{term}」。",
                                       "replace", source, term, old))
    return Proposal(event.key, event.seq, at, epoch, revision, topics, tuple(options), simple)


def substitute(topics, source, old, new):
    """The caller checks the authority, source, terms and revision in the same turn."""
    target, replacement = (source, old), (source, new)
    if target not in topics or replacement in topics:
        return None
    i = topics.index(target)
    return topics[:i] + (replacement,) + topics[i+1:]
