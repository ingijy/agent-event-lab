"""One experimental queue for independent group tasks, trusted changes and dialogue."""
from dataclasses import replace

from eventlab.dialogue import UserTurn
from eventlab.domain import Event, State
from eventlab.feeds import board, probe
from eventlab.model import Job
from eventlab.runtime import Engine
from eventlab.triage import Review, ReviewEngine, feed

ARMS = ("raw", "change", "window", "priority", "local", "filter")
PREFIX = "请只输出算式 "
SUFFIX = " 的结果，不要单位。"


def stream(messages):
    group = [e for e in feed(messages) if e.source == "group"]
    others = [
        Event(130, "organizer", "gate", 1, "北门"),
        Event(155, "chat", "q", 1, "现在去哪个门？"),
        Event(180, "inbox", "urgent", 1, "@我 样机演示提前，请到场"),
        Event(190, "chat", "q", 2, "有新消息吗？"),
        replace(board(), at=563),
        Event(590, "chat", "q", 3, PREFIX + "31 + 18" + SUFFIX),
        Event(1000, "chat", "q", 4, "当前探头温度是多少？"),
        Event(2090, "chat", "q", 5, PREFIX + "37 + 16" + SUFFIX),
    ]
    return sorted([*group, *others, *probe()], key=lambda e: e.at)


class ChangeFirst(Job):
    @property
    def priority(self):
        # Ordinary chat has priority zero and other model reviews have priority one.
        return .5


class Mixed(ReviewEngine):
    """Only for the fixed, explicit grant and streams in notes/mixed.md."""
    def __init__(self, arm, role, *, slots=1):
        if arm not in ARMS:
            raise ValueError("unknown mixed method")
        policy = "each" if arm in ("raw", "change") else "two" if arm == "filter" else "window"
        super().__init__(policy, role, slots=slots, protocol="vote")
        # Discard the old isolated benchmark's initial location; only this stream can provide one.
        self.state = State()
        self.arm, self.facts = arm, True
        self.out["method"] = arm

    def chat_job(self, event):
        return UserTurn("chat", event.at, (event,))

    def arrive(self, event):
        if event.source in ("chat", "group"):
            return super().arrive(event)
        if event.source not in ("organizer", "screen", "probe", "inbox"):
            raise ValueError("grant changes require a new trial")
        card, reason = self.state.apply(event)
        self.log(event.at, event.source, reason)
        if self.arm in ("local", "filter"):
            if card:
                self.inline.append(card)
        elif card or self.arm == "raw":
            kind = ChangeFirst if self.arm == "priority" else Job
            self.queue(kind("event", event.at, (event,), (card,) if card else ()))

    def flush(self, at):
        super().flush(at)  # close a role window first, never pass it to the unrelated card batch
        Engine.flush(self, at)

    def take(self, at):
        # Unlike the original single-source experiment, not every event job is a group review.
        job = Engine.take(self, at)
        if isinstance(job, Review):
            self.unstarted -= len(job.events)
        return job
