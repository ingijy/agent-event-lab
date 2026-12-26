"""Single-question policy for a trusted, fixed-format, two-session fixture.

Clock values are foreground receipt times in milliseconds. The date and title
are fixed. No arbitrary calendar, simultaneous writers or delayed notification
service is supported. The policy never sees example numbers or reference labels.
"""
from dataclasses import dataclass
import re

PROGRESS_MS = 25
LIMIT_MS = 150
POLICIES = ("原版", "就绪优先", "分开判定")
SESSIONS = {"09:00": "上午场", "14:00": "下午场", "": None}
GATES = {"NORTH": "北门", "SOUTH": "南门", "EAST": "东门", "WEST": "西门"}
NOTICE = re.compile(r"青屿开放日，(上午场|下午场|有一场)(?:活动取消|(?:改在|确认在)([东西南北]门)集合)。")


def gate_from_card(text):
    match = re.fullmatch(r"OPENDAY(NORTH|EAST|SOUTH|WEST)GATEREV[0-9]+", "".join(text.split()))
    return GATES[match[1]] if match else "核实"


def message(result):
    if result is None:
        return None
    return {
        "核实": "请先核实你参加哪一场。",
        "核实中": "正在核实新到的门牌。",
        "超时": "门牌暂时读不出来，还不能确认入口。",
        "取消": "你选的这场活动已取消。",
        "无记录": "我还没有收到可用的集合记录。",
    }.get(result, "去" + result + "。")


@dataclass(frozen=True)
class Fact:
    sampled: float
    seen: float
    value: str


def newest(facts):
    if not facts:
        return "无记录"
    sample = max(f.sampled for f in facts)
    values = {f.value for f in facts if f.sampled == sample}
    return values.pop() if len(values) == 1 else "核实"


class Visit:
    """Process events in foreground order. A closed question never reopens."""

    def __init__(self, choice):
        self.session = SESSIONS[choice]
        self.office = None
        self.scope = None
        self.cards = []
        self.pending = None
        self.asked = None
        self.progress_sent = False
        self.closed = False
        self.last_clock = float("-inf")

    def tick(self, now):
        if now < self.last_clock:
            raise ValueError("foreground time moved backwards")
        self.last_clock = now

    def notice(self, now, posted, text):
        self.tick(now)
        if self.closed:
            return
        match = NOTICE.fullmatch(text)
        if not match or posted > now or self.office is not None:
            raise ValueError("expected one trusted notice, already published")
        session, gate = match.groups()
        self.scope = "unknown" if self.session is None or session == "有一场" else (
            "same" if self.session == session else "other")
        self.office = Fact(posted, now, gate or "取消")

    def superseded(self, sampled):
        return self.scope == "same" and self.office.sampled > sampled

    def arrive(self, now, sampled):
        self.tick(now)
        if self.closed or self.asked is not None or self.pending is not None or sampled > now:
            raise ValueError("unexpected image")
        if self.superseded(sampled):
            return False
        self.pending = sampled
        return True

    def decode(self, now, text):
        self.tick(now)
        if self.pending is None:
            raise ValueError("no image in flight")
        if not self.closed:
            self.cards.append(Fact(self.pending, now, gate_from_card(text)))
        self.pending = None

    def current(self):
        value = newest(self.cards)
        if self.scope in (None, "other"):
            return value
        amended = newest(self.cards + [self.office])
        if self.scope == "unknown" and amended != value:
            return "核实"
        return amended

    def ask(self, now):
        self.tick(now)
        if self.asked is not None or self.closed:
            raise ValueError("only one question in this fixture")
        self.asked = now
        return self.current()

    def withdraw(self, now):
        self.tick(now)
        self.closed = True

    def decide(self, now, policy="分开判定"):
        self.tick(now)
        if self.closed or self.asked is None:
            return None
        if policy not in POLICIES:
            raise ValueError("unknown policy")
        deadline = self.asked + LIMIT_MS
        waiting = self.pending is not None and not self.superseded(self.pending)
        if now < deadline and waiting:
            if self.progress_sent or now < self.asked + PROGRESS_MS:
                return None
            self.progress_sent = True
            return "核实中"
        self.closed = True
        if now < deadline:
            return self.current()
        if policy == "原版":
            return "超时"
        if policy == "就绪优先":
            return "超时" if waiting else self.current()

        # A timeout limits the wait for an image. It must not discard a
        # decisive, newer notice already available at the moment of commitment.
        versions = [card.sampled for card in self.cards]
        if self.pending is not None:
            versions.append(self.pending)
        if self.superseded(max(versions, default=float("-inf"))):
            return self.office.value
        if self.pending is not None or not self.cards or self.cards[-1].seen >= deadline:
            return "超时"
        return self.current()
