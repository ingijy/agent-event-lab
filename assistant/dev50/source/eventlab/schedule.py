"""Replay the scheduling observations of one bounded, model-free session.

An arrival millisecond does not encode whether a user submitted the next
command before or after a write. Record clock reads and queue observations,
not application decisions. Replay calls the real scheduler and the real
session. It cannot see the expected text. No thread is started for a model.
"""
import threading
import time

from .ingress import LiveInbox
from .runtime import ReplayInput


def require(test, reason):
    if not test:
        raise ValueError("记录不一致，" + reason)


class Observed:
    """A proxy for the single consumer, never for the posting threads."""
    def __init__(self, inbox):
        self.source = inbox
        self.origin = inbox.origin
        self.owner = threading.get_ident()
        self.steps = []
        self.consumed = 0
        self.overflow = False

    def record(self, *step):
        if len(self.steps) < 500_000:
            self.steps.append(list(step))
        else:
            self.overflow = True

    def live(self):
        value = self.source.live()
        self.record("live", value)
        return value

    def clock(self):
        at = self.source.clock()
        if threading.get_ident() == self.owner:
            self.record("clock", at)
        return at

    def pop_due(self, at):
        event = self.source.pop_due(at)
        self.consumed += int(event is not None)
        self.record("pop", at, event is not None)
        return event

    def due(self, at):
        result = self.source.due(at)
        self.record("due", at, result)
        return result

    def read_boundary(self):
        at, pending = self.source.read_boundary()
        self.record("boundary", at, self.consumed + len(pending))
        return at, pending

    def pause(self, active, deadline):
        self.record("pause", deadline, len(active))
        self.source.pause(active, deadline)

    def pause_for_confirmation(self, confirmations, active, deadline):
        # Playback needs the same inbox observations and write order, never
        # the model-equivalent of another request or an invented deadline.
        self.record("pause", deadline, len(active))
        confirmations.pause(self.source, active, deadline)

    def acknowledged(self):
        # With a custom millisecond clock the process timer is a different
        # timeline. Keep the supplied clock resolution, including genuine ties.
        end = (time.perf_counter_ns() - self.origin if type(self.source).clock is LiveInbox.clock
               else self.source.clock() * 1_000_000)
        self.record("written", end)
        return end


class Playback(ReplayInput):
    """Reproduce visibility at the input port, including ties and queued edits."""
    def __init__(self, events, steps):
        super().__init__(events)
        require(isinstance(steps, list) and 0 < len(steps) <= 500_000, "记录长度")
        self.steps = steps
        self.cursor = self.now = self.known = self.done_ns = 0
        self.closed = False

    def take(self, name, fields):
        require(self.cursor < len(self.steps), "缺少 " + name)
        row = self.steps[self.cursor]
        self.cursor += 1
        require(type(row) is list and len(row)==fields+1 and row[0]==name,
                f"第 {self.cursor} 步应为 {name}")
        return row[1:]

    def advance(self, at):
        require(type(at) is int and self.now <= at <= 86_400_000, "时钟倒退或超出一天")
        require(at >= self.done_ns // 1_000_000, "下一次读取时钟早于上一次写出")
        self.now = at
        return at

    def clock(self):
        at, = self.take("clock", 1)
        return self.advance(at)

    def live(self):
        value, = self.take("live", 1)
        require(type(value) is bool and not (self.closed and value), "收尾后重新打开")
        if not value:
            require(self.index == len(self.events), "尚未消费完就收尾")
            self.closed = True
        return value

    def available(self, op, at):
        stamp, visible = self.take(op, 2)
        require(type(stamp) is int and stamp == at == self.now and type(visible) is bool,
                "取件时刻或状态")
        next_at = self.events[self.index].at if self.index < len(self.events) else None
        if visible:
            require(not self.closed and next_at is not None and next_at <= at, "提前取用未来事件")
            self.known = max(self.known, self.index+1)
        else:
            # An event stamped at the same millisecond may still be posted later.
            require(self.known <= self.index and (next_at is None or next_at >= at), "漏过已到输入")
        return visible

    def pop_due(self, at):
        if self.available("pop", at):
            self.index += 1
            return self.events[self.index-1]
        return None

    def due(self, at):
        return self.available("due", at)

    def read_boundary(self):
        at, end = self.take("boundary", 2)
        self.advance(at)
        require(type(end) is int and self.index <= self.known <= end <= len(self.events),
                "已受理输入范围")
        require(not end or self.events[end-1].at <= at, "未来事件进入受理范围")
        require(end == len(self.events) or self.events[end].at >= at, "受理范围漏项")
        self.known = end
        return at, self.events[self.index:end]

    def pause(self, active, deadline):
        stamp, busy = self.take("pause", 2)
        require(not active and type(busy) is int and busy == 0 and
                type(stamp) is type(deadline) and stamp == deadline, "等待点或模型占用有变化")

    def acknowledged(self):
        end, = self.take("written", 1)
        require(type(end) is int and self.done_ns <= end <= 86_400_000_000_000
                and self.now <= end // 1_000_000, "受理前写出或写出时间倒退")
        self.done_ns = end
        return end

    def complete(self):
        require(self.cursor == len(self.steps) and self.closed and self.index == len(self.events),
                "存在未处理的事件或记录")
