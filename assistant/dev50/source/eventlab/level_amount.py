"""Recognize exact, non-negative integer quantities next to a registered unit.

Ambiguous spoken numbers (such as 一百二), ranges, fractions and estimates
are never rounded. Reading the unit cannot confer authority over a device.
"""
from dataclasses import dataclass
import re

_DIGITS = "零一二三四五六七八九"
_POWERS = {"千": 1000, "百": 100, "十": 10}
_INTEGER = re.compile(r"([0-9零〇一二两三四五六七八九十百千]+) *")
_WIDTH = str.maketrans("０１２３４５６７８９", "0123456789")
_DIRECTION = re.compile(r"(低于|少于|小于|不到|不超过|不高于|降到|降至|<=|≤|<) *")
_STRICT = frozenset(("低于", "少于", "小于", "不到", "<"))


def _spoken(value):
    out = ""
    for place, size in _POWERS.items():
        digit, value = divmod(value, size)
        if digit:
            if not (place == "十" and digit == 1 and not out):
                out += _DIGITS[digit]
            out += place
        elif out and value and not out.endswith("零"):
            out += "零"
    return out + (_DIGITS[value] if value or not out else "")


def _integer(s):
    if s.isascii():
        return int(s) if len(s) <= 19 else None
    if s == "两":
        return 2
    s = re.sub("两(?=[千百])", "二", s.replace("〇", "零"))
    previous, digit, total = 10000, None, 0
    for ch in s:
        if ch in _DIGITS:
            digit = _DIGITS.index(ch)
        elif ch in _POWERS and _POWERS[ch] < previous:
            previous = _POWERS[ch]
            total += (digit if digit is not None else 1) * previous
            digit = None
        else:
            return None
    value = total + (digit or 0)
    return value if _spoken(value) == s else None


def decimal(text, unit):
    """Replace only complete numbers followed by the declared unit."""
    text = text.translate(_WIDTH)

    def convert(m):
        if text.startswith(unit, m.end()):
            n = _integer(m[1])
            if n is not None:
                return str(n)
        return m[0]

    return _INTEGER.sub(convert, text)


def single_unit(text, specs):
    """Recognize a unit, without picking one of its possible sources."""
    units = {s.unit for s in specs.values()}
    found = {unit for m in _INTEGER.finditer(text.translate(_WIDTH))
             for unit in units if text.startswith(unit, m.end())}
    if len(found) == 1:
        return found.pop()
    return None


@dataclass(frozen=True)
class Boundary:
    number: int
    unit: str
    strict: bool

    def limit(self, spec):
        n = self.number - int(self.strict)
        if spec.unit == self.unit and 0 <= n <= self.number <= spec.maximum:
            return n
        return None


def read_boundary(text, unit):
    """A reply supplying a missing limit must give the entire comparison."""
    matched = _DIRECTION.match(text)
    if not matched:
        return None
    tail = decimal(text[matched.end():], unit)
    number = re.fullmatch(r"([0-9]{1,19}) *" + re.escape(unit), tail)
    if number:
        return Boundary(int(number[1]), unit, matched[1] in _STRICT)
    return None
