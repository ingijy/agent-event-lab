"""Small closed language for two nonnegative counts in the same unit.

A host advertises public column *names*. Observations never specify an
operator or an owner preference. Conditions have no code execution path.
"""
from dataclasses import dataclass
import operator


# Stored canonical symbols, public spelling, predicate, reversed symbol.
OPS = {
    "<": ("小于", operator.lt, ">"),
    "<=": ("小于等于", operator.le, ">="),
    "==": ("等于", operator.eq, "=="),
    "!=": ("不等于", operator.ne, "!="),
    ">=": ("大于等于", operator.ge, "<="),
    ">": ("大于", operator.gt, "<"),
}


@dataclass(frozen=True)
class Columns:
    """Host-verified names of two public count fields, not the values."""
    title: str
    first: str
    second: str
    unit: str

    def __post_init__(self):
        for name in (self.title, self.first, self.second, self.unit):
            if (type(name) is not str or not 1 <= len(name) <= 40 or not name.isprintable()
                    or name != name.strip() or set(name).intersection("「」<>≠≤≥=!")):
                raise ValueError("对照名称和单位须为单行可见文字，不得包含比较符号或引号。")
        if self.first.replace(" ", "") == self.second.replace(" ", ""):
            raise ValueError("请分别命名两个可比较的量。")

    def expression(self, symbol):
        return f"「{self.first}」{OPS[symbol][0]}「{self.second}」"

    def exact(self, request):
        """Accept just a complete, unambiguous predicate. No substring matches."""
        compact = request.replace(" ", "").removesuffix("。")
        a, b = (s.replace(" ", "") for s in (self.first, self.second))
        found = set()
        for op, (word, _, reverse) in OPS.items():
            for lhs, rhs, key in ((a, b, op), (b, a, reverse)):
                for sign in (op, word) + (("=",) if op == "==" else ()):
                    expr = lhs + sign + rhs
                    if compact in (expr, expr + "时提醒我"):
                        found.add(key)
        return found.pop() if len(found) == 1 else None


def _parts(text):
    action, _, rest = text.partition(" ")
    name, _, request = rest.strip().partition(" ")
    return action, name, request.strip()


@dataclass(frozen=True)
class _Subscription:
    generation: int = 0
    enabled: bool = True
    symbol: str | None = None
    authority: int = 0

    def applies(self, generation, counts):
        return (self.enabled and self.generation == generation and self.symbol is not None
                and counts is not None and OPS[self.symbol][1](*counts))
