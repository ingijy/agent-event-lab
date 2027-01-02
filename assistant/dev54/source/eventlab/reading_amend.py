"""A one-turn correction after a delivered measurement.

The caller consumes the context *before* routing each personal input. It must
revalidate the returned request through the normal live writer. No feed, value,
permission, provider reply, or previous utterance is an input here.
"""
from dataclasses import dataclass
import re

from . import catalogue as cat
from .owner import _WorkTurn
from .questions import _CORRECT, _UNSAFE
from .reading_intent import ReadingRequest, _NOW, _RULE_QUERY


@dataclass(frozen=True)
class Answered:
    key: str
    seq: int
    ack_at: int
    epoch: int
    number: int
    purpose: str


ASK_AGAIN = object()
_ERROR = re.compile(r"(?:我)?(?:问|说|查|读|选)?错了?[，,] *(.+)")
_SAME_NOW = re.compile(rf"{cat._PREFIX}(?:{cat._QUERY})?{_NOW}的?{cat._FIGURE}{cat._AMOUNT}")
_NAME = re.compile(r"[\w-]{2,32}")
_OTHER = re.compile(r"(?:不|勿|别|未|非|他|她|有人|别人|转述|引用|翻译|假设|倘若)")


def _conflicted(body, rows, reserved):
    # A registered phrase can itself look like a negative, quoted action,
    # combined selection, or a command. Do not let longest-match erase ambiguity.
    if any(name and name in body for name in reserved):
        return True
    names = {word for _, site, metric, _ in rows for word in (site, metric) if word}
    for name in names:
        if name not in body:
            continue
        if _OTHER.match(name):
            return True
        if any(name[:m.start()] in names and name[m.end():] in names
               for m in re.finditer("[和与或及]", name)):
            return True
    return False


def _switch(body, unit):
    """Only a stated purpose can change purpose. A unit cannot select an item."""
    masked = body
    if unit:
        masked = re.sub(rf"({cat._HOW}){re.escape(unit)}", lambda m: m[1] + cat._UNIT,
                        body, count=1)
    if _SAME_NOW.fullmatch(masked):
        return "current"
    rule = _RULE_QUERY.fullmatch(cat._METRIC + body)
    if rule and rule["target"] == cat._METRIC and (not rule["unit"] or rule["unit"] == unit):
        return "condition"
    return None


def _slot(body, rows, old):
    """A field must have one role and one spelling across the entire catalogue."""
    if not body or len(body) > 64:
        return None
    names = {(role, row[role]) for row in rows for role in (1, 2) if row[role]}
    hits = [(r, s) for r, s in names if cat.choose(body, {s: True})]
    if len(hits) != 1:
        return None
    role, name = hits[0]
    if (not _NAME.fullmatch(name) or cat._ID.fullmatch(name)
            or any(name == row[3] for row in rows)):
        return None
    # Do not remove unit-conflicting or hidden rows before counting.
    other = 3 - role
    candidates = [r for r in rows if r[role] == name and r[other] == old[other]]
    if len(candidates) != 1:
        return None
    row = candidates[0]
    if row[0] == old[0] or role == 1 and row[3] != old[3]:
        return None
    return row[0]


def amend(previous, event, now, epoch, captions, watches=(), *, reserved=frozenset()):
    """None defers to normal routing. ASK_AGAIN requires a local, read-free notice."""
    if (previous is None or type(event) is not _WorkTurn or event.source != "chat"
            or event.key != previous.key or event.seq <= previous.seq
            or previous.epoch != epoch or previous.purpose not in ("current", "condition")
            or not previous.ack_at <= event.issued <= event.at <= now < previous.ack_at + 60_000):
        return None
    line = event.value
    if type(line) is not str or not 0 < len(line) <= 256 or not line.isprintable():
        return None
    # Never skip an arbitrary initial clause. A bare label after an answer is idle.
    correction = _CORRECT.fullmatch(line) or _ERROR.fullmatch(line)
    if not correction:
        return None
    body = correction[1].strip().rstrip("。？?").strip()
    if (not body or " " in body or _UNSAFE.search(body) or _OTHER.match(body)
            or (watches and len(watches) != len(captions))):
        return ASK_AGAIN
    rows = tuple(cat._parts(captions, watches))
    if len(rows) != len(captions) or not 1 <= previous.number <= len(rows):
        return ASK_AGAIN
    old = rows[previous.number - 1]
    if (not old[1] or captions.count(captions[old[0] - 1]) != 1
            or _conflicted(body, rows, reserved)):
        return ASK_AGAIN
    proposals = []
    if number := _slot(body, rows, old):
        proposals.append(ReadingRequest(number, purpose=previous.purpose))
    if (purpose := _switch(body, old[3])) and purpose != previous.purpose:
        proposals.append(ReadingRequest(old[0], purpose=purpose))
    # A complete replacement supplies both fields and the purpose independently.
    full = cat.resolve(body, captions, watches)
    if full and full[1] is not None:
        purpose, number, _ = full
        _, site, metric, _ = rows[number - 1]
        mask = cat._mask(body, [(site, cat._SITE), (metric, cat._METRIC)])
        if cat._SITE in mask and cat._METRIC in mask:
            proposals.append(ReadingRequest(number, purpose=purpose))
    if len(proposals) != 1:
        return ASK_AGAIN
    request = proposals[0]
    if captions.count(captions[request.number - 1]) != 1:
        return ASK_AGAIN
    return request
