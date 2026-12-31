"""One trusted, continuously readable personal calendar with strictly increasing Updated.

Only bind rows already verified as belonging to this calendar and this person.
The connector must guarantee the revision contract, including cancellations.
Single writer per calendar. No authorization, roster inference or polling here.
"""
from datetime import datetime, timezone
import re

from eventlab.session import Source

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
INACTIVE = "该日历事项已取消。"


def source_seq(message_id, event_id):
    """Decode gcal MessageID:Updated from the listener without losing nanoseconds."""
    prefix = message_id + ":"
    if not event_id.startswith(prefix):
        raise ValueError("事件与修订不属于同一事项")
    match = re.fullmatch(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]{1,9}))?Z",
                         event_id[len(prefix):])
    if not match:
        raise ValueError("缺少可排序的上游修订，请先回查原件")
    instant = datetime.fromisoformat(match[1]).replace(tzinfo=timezone.utc)
    span = instant - EPOCH
    seq = (span.days * 86400 + span.seconds) * 10**9 + int((match[2] or "").ljust(9, "0"))
    if seq <= 0:
        raise ValueError("超出此适配器的时间范围")
    return seq


class CalendarInbox:
    def __init__(self, box, keys):
        self.inbox = Source(box, "inbox")
        self.keys = dict(keys)  # fixed ID map for this account + calendar only
        if not self.keys or len(self.keys) != len(set(self.keys.values())):
            raise ValueError("不同事项须有不同的专用来信键")
        self.last = {}

    def post(self, message_id, event_id, kind, *, summary="", start=""):
        key = self.keys[message_id]
        seq = source_seq(message_id, event_id)
        if seq <= self.last.get(key, 0):
            raise ValueError("来源修订未递增")
        if kind == "cancelled":
            value = INACTIVE  # never include removed content or a new recipient
        elif kind in ("created", "updated") and all(
                isinstance(s, str) and s.strip() and s.isprintable() for s in (summary, start)):
            value = f"@我 {summary}，开始时间 {start}"
        else:
            raise ValueError("未支持的动作或缺少可显示的安排")
        event = self.inbox.post(key, seq, value)
        if event is None:
            raise RuntimeError("本次输入未获接收")
        self.last[key] = seq
        return event


# Synthetic, pre-authorized Google personal calendar, never a general mailbox.
KEYS = {"A": "demo_primary_a", "B": "demo_primary_b"}
TITLE = "样片交接"


def bind(box):
    return CalendarInbox(box, KEYS)


def initial(adapter, ids=("A", "B")):
    return [adapter.post(i, i + ":2030-04-10T07:00:00.000000001Z", "created",
                         summary=TITLE, start={"A": "2030-04-12T09:10:00Z",
                                               "B": "2030-04-12T13:40:00Z"}[i])
            for i in ids]


def cancel(adapter, target):
    return adapter.post(target, target + ":2030-04-10T07:00:00.000000002Z", "cancelled")
