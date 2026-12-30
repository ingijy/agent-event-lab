"""One retry against two trusted source snapshots. No access to future pages or labels."""
from dataclasses import dataclass

from eventlab.attention import ALLOW, QUIET
from eventlab.desk import parse
from .outbox import accept, deliver

DEADLINE = 300
WAITS = {"now": 0, "wait100": 100, "wait300": 300}
MODES = (*WAITS, "snapshot", "position", "generation", "log")
LANES = ("mail", "control")


@dataclass(frozen=True)
class Head:
    position: int
    value: str
    generation: int | None = None


@dataclass(frozen=True)
class Page:
    """End implies no next cursor. Absence of both is a failed/expired sync."""
    stream: int
    round_id: str
    lane: str
    cursor: str
    following: str | None = None
    end: Head | None = None
    changes: tuple[tuple[int, str], ...] = ()


def check_line(lane, line, key):
    e = parse(line, 1)
    if lane == "control":
        if e.source != "control" or line not in (ALLOW, QUIET):
            raise ValueError("outside the permission stream")
    elif e.source != "inbox" or e.key != key:
        raise ValueError("outside the message stream")


def counter(value):
    return type(value) is int and value >= 0


class Retry:
    """Single owner, one original packet, one decision. The caller owns round identity."""
    def __init__(self, stream, round_id, mode, original, start):
        if mode not in MODES or set(original) != set(LANES) or set(start) != set(LANES):
            raise ValueError("need both sources and a known method")
        if not counter(stream) or not all(type(x) is str and x for x in (round_id, *start.values())):
            raise ValueError("missing request scope")
        self.stream, self.round_id, self.mode = stream, round_id, mode
        self.original, self.next = dict(original), dict(start)
        self.key = parse(original["mail"].value, 1).key
        for lane, head in original.items():
            check_line(lane, head.value, self.key)
            if not counter(head.position) or (mode == "generation" and not counter(head.generation)):
                raise ValueError("unusable starting checkpoint")
        self.ordered = mode in WAITS or mode == "log"
        self.applied = self.original.copy()
        self.seen = {lane: set() for lane in LANES}
        self.ends, self.changes = {}, []
        self.time = 0
        self.failed = self.done = False

    def _validate(self, page):
        lane = page.lane
        if (type(page.stream) is not int or page.stream != self.stream or page.round_id != self.round_id
                or lane not in self.next or page.cursor != self.next[lane]):
            raise ValueError("wrong scope or page")
        if (page.end is None) == (page.following is None):
            raise ValueError("expired or ambiguous cursor")
        if page.following is not None and (
            not isinstance(page.following, str) or not page.following or page.following == page.cursor
            or page.following in self.seen[lane]
        ):
            raise ValueError("reused continuation")
        if not self.ordered and page.changes:
            raise ValueError("history not available in snapshot mode")
        current = self.applied[lane]
        for pos, line in page.changes:
            if not counter(pos) or pos != current.position + 1:
                raise ValueError("gap in source log")
            check_line(lane, line, self.key)
            current = Head(pos, line)
        h = page.end
        if h is not None:
            check_line(lane, h.value, self.key)
            if not counter(h.position) or h.position < current.position:
                raise ValueError("position regression")
            if self.ordered or h.position == current.position:
                if (h.position, h.value) != (current.position, current.value):
                    raise ValueError("incomplete log or changed identity")
            if self.mode == "generation":
                start = self.original[lane]
                if not counter(h.generation) or not 0 <= h.generation-start.generation <= h.position-start.position:
                    raise ValueError("missing or inconsistent generation")
                if h.generation == start.generation and h.value != start.value:
                    raise ValueError("same generation with different state")
        return current

    @property
    def cutoff(self):
        return WAITS.get(self.mode, DEADLINE)

    def _advance(self, at):
        if self.failed or self.done:
            raise ValueError("round closed")
        if not counter(at) or not self.time <= at <= self.cutoff:
            self.failed = True
            raise ValueError("outside observation window")
        self.time = at

    def observe(self, at, page):
        self._advance(at)
        self.failed = True
        current = self._validate(page)
        lane = page.lane
        self.seen[lane].add(page.cursor)
        self.applied[lane] = current
        self.changes.extend((lane, pos, line) for pos, line in page.changes)
        if page.end is not None:
            self.ends[lane] = page.end
            del self.next[lane]
        else:
            self.next[lane] = page.following
        self.failed = False

    def decide(self, at):
        """Return only observed inputs. A timeout never becomes evidence of completion."""
        self._advance(at)
        if at < self.cutoff and (self.mode in WAITS or self.next):
            return None
        self.done = True
        if self.mode not in WAITS and self.next:
            return "timeout", ()
        if self.ordered:
            return "review", tuple(self.changes)
        if self.mode in ("position", "generation"):
            if any(getattr(self.ends[s], self.mode) != getattr(self.original[s], self.mode) for s in LANES):
                return "blocked", ()
        return "review", tuple((s, self.ends[s].position, self.ends[s].value)
                               for s in LANES if self.ends[s].position != self.original[s].position)


def retry_one(sender, recipient, packet, trial, pages, on_boundary):
    """Process ordered response batches. No other sender writes during the decision."""
    def apply(result):
        reason, changes = result
        if reason != "review":
            return reason
        for lane, position, line in changes:
            accept(sender, trial.stream, f"{lane}/{position}", line)
        return deliver(sender, recipient, trial.stream, packet, "guarded", on_boundary)

    for at, batch in pages:
        for page in batch:
            trial.observe(at, page)
        result = trial.decide(at)
        if result is not None:
            return apply(result)
    return apply(trial.decide(trial.cutoff))
