"""Bounded drafts for one turn. Never treat even a singleton as an instruction.

The caller must offer abstention and independently check the intended operation,
owner, source, scope, current catalogue and revision. No state or I/O here.
"""
from dataclasses import dataclass
import re

from . import level_intent as lang
from . import rule_scope
from .level_amount import Boundary, decimal
from .warning_text import WarningRequest, _RISK


@dataclass(frozen=True)
class ChoiceMenu:
    requests: tuple[WarningRequest, ...]
    issue: str = ""
    # Half-open offsets in the unmodified turn. Never quote a normalized value
    # as the original number, especially after a strict inequality.
    device_span: tuple[int, int] | None = None
    amount_spans: tuple[tuple[int, int], ...] = ()
    number: int | None = None


_DEVICE = "请单独指明一台设备的登记全名或代号。"
_INTENT = "请单独说明是想查、撤销，还是设置本人的持续低值提醒。"
_MEASURE = "请用同一个非负整数和登记单位说明低值界限，并说明等于时是否也提醒。"
# A continuation must start with grammar, not with another piece of a unit.
# In particular a time marker alone cannot consume the end of a longer unit.
_END = re.compile(
    r" *(?:$|(?:的?时候|时)? *(?:[，,。！!？?]|[就才都再也]|整|了|" + lang._ALERT + r"))")
# A repeated measurement can describe the equality case. It must occupy a
# separate clause, with no additional subject or unmatched comparison.
_ECHO = "\x05"
_BREAK = re.compile("[，,。！!？?]")
_EQUAL = re.compile(r"(?:^|[，,。！!？?]) *(?:[恰正刚]好|等于|[=＝])? *$")
_AFTER = re.compile(r" *(?:都|也)?(?P<op>" + lang._STRICT + r"|" + lang._INCL + r")")
_NUMERIC = re.compile(lang._DIGIT + r"+")
_RESERVED = re.compile(r"(?:" + _RISK.pattern + r") *$")
_SIGN = re.compile(r"[\w.+\-~/%:＝=<>≥≤－＋−．、到至约第] *$", re.ASCII)


def _mask(raw, start, end, marker):
    return raw[:start] + marker * (end - start) + raw[end:]


def _unbound_number(rest, specs):
    """Discard only numeral positions already owned by a complete verb.

    Keep source offsets and all possible measurements. This affects drafts
    only. Even a unique result is not an instruction or a permission grant.
    """
    left = {i for i,ch in enumerate(rest) if ch.isnumeric() or ch == "两"}
    if left:
        for verb in lang._CHANGE.finditer(rest):
            if rest[verb.end():].lstrip()[:1] not in "，,。！!？?":
                continue
            for i in range(*verb.span()):
                if i in left and not any(rest[i+1:].lstrip().startswith(s.unit) for s in specs.values()):
                    left.remove(i)
    return bool(left)


def _asks_for_value(raw, spec, edits):
    # A single assignment whose object is the question itself ("...多少")
    # can support a read-only choice. A second edit or literal cannot.
    if len(edits) != 1 or not lang._ASSIGN.fullmatch(edits[0][0]):
        return False
    suffix = raw[edits[0].end():].strip()
    return bool(re.fullmatch(rule_scope._WHAT + " *" + re.escape(spec.unit)
                             + lang._FINAL.pattern, suffix))


def _amounts(raw, spec, specs):
    """Keep every number. A second spelling may only corroborate the first."""
    # Match the literal unit *before* interpreting the number. A unit may
    # begin with a numeral (千瓦时), include punctuation, or itself contain digits.
    pattern = re.compile(r"(" + lang._DIGIT + r"+) *(" + re.escape(spec.unit) + r")")
    spans, values, strictness = [], set(), set()
    rest = raw
    for match in pattern.finditer(raw):
        start, end = match.span()
        left = raw[:start]
        right = raw[end:].lstrip(" " + lang._FIELD)
        if any(len(s.unit) > len(spec.unit) and raw.startswith(s.unit, match.start(2))
               for s in specs.values()):
            return None
        digits = decimal(match[1] + lang._UNIT, lang._UNIT)
        if not re.fullmatch("[0-9]{1,19}" + lang._UNIT, digits):
            return None
        values.add(int(digits[:-1]))
        prefix = lang._PREFIX.search(left)
        if prefix and prefix["relative"]:
            return None
        assigned = lang._ASSIGN.search(left) or lang._REMAINDER.search(left)
        if prefix:
            if _SIGN.search(left[:prefix.start()]):
                return None
            strictness.add(bool(prefix["strict"]))
        post = lang._POST.match(right) or _AFTER.match(right)
        echo = not (prefix or assigned or post)
        if echo:
            if not spans or not _EQUAL.search(left):
                return None
        elif not (prefix or assigned) and (_SIGN.search(left) or _RESERVED.search(left)):
            return None
        if post:
            strictness.add(bool(re.fullmatch(lang._STRICT, post[0].strip().lstrip("都也"))))
            right = right[post.end():]
        if not _END.match(right) and not (echo and lang._NEGATIVE.match(right)):
            return None
        spans.append((start, end))
        rest = _mask(rest, start, end, _ECHO if echo else lang._LIMIT)
    # An unconsumed numeral includes dates, fractions, repetition counts,
    # unknown units and a second, possibly contradictory parameter.
    if (len(values) != 1 or len(strictness) > 1
            or _unbound_number(rest, specs)):
        return None
    return values.pop(), tuple(spans), tuple(sorted(strictness)) or (False, True), rest


def _consistent(context, directions):
    """A signed equality case can corroborate but never create a direction."""
    for part in _BREAK.split(context):
        negative = lang._NEGATIVE.search(part)
        if _ECHO not in part:
            if negative:
                return False
            continue
        if lang._LIMIT in part or lang._CHANGE.search(part) or lang._FINISHED.search(part):
            return False
        if negative:
            # Descriptive negation following an exact repeated value is
            # compatible only with a strict bound already grounded elsewhere.
            if (negative[0] != "不" or negative.start() < part.index(_ECHO)
                    or directions != (True,) or lang._HINT.search(part)):
                return False
        elif lang._HINT.search(part) and directions != (False,):
            return False
    return True


def describe_choices(text, specs) -> ChoiceMenu:
    """Explain missing evidence. No raw user text is returned as an instruction."""
    if type(text) is not str or not 0 < len(text) <= 512 or not text.isprintable():
        return ChoiceMenu((), _INTENT)
    points = lang._mentions(text, specs)
    if len(points) != 1:
        return ChoiceMenu((), _DEVICE)
    a, b, alias = points.pop()
    label = text[a:b]
    if not lang._safe_label(label) or _NUMERIC.fullmatch(label):
        return ChoiceMenu((), _DEVICE)
    spec = specs[alias]
    raw = _mask(text, a, b, lang._POINT)
    fields = lang._bind_field(raw, {s.field for s in specs.values()})
    if fields:
        if len(fields) != 1 or next(iter(fields))[2] != spec.field:
            return ChoiceMenu((), "请核对设备和登记字段。", (a, b))
        i, j, field = fields.pop()
        if not lang._safe_label(field) or _NUMERIC.fullmatch(raw[i:j]):
            return ChoiceMenu((), _INTENT, (a, b))
        raw = _mask(raw, i, j, lang._FIELD)

    def stop(issue):
        return ChoiceMenu((), issue, (a, b))

    if lang._FOREIGN.search(raw) or lang._UNSAFE.search(raw):
        return stop(_INTENT)
    # Reuse existing action markers. These only *narrow the draft space*.
    # Even a perfectly literal menu can come from an unrelated conversation.
    clear = lang._CLEAR.findall(raw)
    query = lang._QUERY.search(raw) or re.search(rule_scope._WHAT, raw) or lang._PRESENT.search(raw)
    edits = list(lang._CHANGE.finditer(raw))
    policy = re.search(rule_scope._POLICY, raw)
    if clear or query:
        if (len(clear) > 1 or (clear and query) or lang._NEGATIVE.search(raw)
                or edits and not (query and _asks_for_value(raw, spec, edits))
                or re.search(lang._DIGIT, raw.replace("一下", ""))):
            return stop(_INTENT)
        if not policy and not (query and re.search(rule_scope._CONFIG, raw)):
            return stop(_INTENT)
        return ChoiceMenu((WarningRequest("clear" if clear else "show", alias),), "", (a, b))
    if len(edits) > 1 or re.search("[?？]", raw) or not re.search(lang._ALERT, raw):
        return stop(_INTENT)
    result = _amounts(raw, spec, specs)
    if result is None:
        return stop(f"登记单位为「{spec.unit}」。" + _MEASURE)
    number, spans, directions, rest = result
    context = lang._DIRECTION.sub("", rule_scope.standing(rest))
    if not _consistent(context, directions) or lang._ONCE.search(context) or lang._TEMP.search(context):
        return stop(_INTENT)
    choices = []
    for strict in directions:
        limit = Boundary(number, spec.unit, strict).limit(spec)
        if limit is not None and spec.low < limit:
            choices.append(WarningRequest("set", alias, limit))
    issue = ""
    if not choices:
        issue = "请核对原数和登记量程。换算后的提醒值必须高于设备低值线。"
    elif len(directions) > 1:
        issue = "请确认等于原数时是否也提醒。超出登记范围的选项已略去。"
    return ChoiceMenu(tuple(choices), issue, (a, b), spans, number)


def build_choices(text, specs) -> tuple[WarningRequest, ...]:
    """At most two inert alternatives, in inclusive then strict order."""
    return describe_choices(text, specs).requests


# The presentation and the selection share one immutable table. The host owns
# the catalogue. No string, reader reply or provider result is parsed back as
# the device, the operation or the new value.
@dataclass(frozen=True)
class PendingChoice:
    point: str
    revision: int
    choices: tuple[tuple[str, WarningRequest], ...]

    def select(self, text, current):
        if self.revision == current:
            for command, item in self.choices:
                if command == text:
                    return lang.Resolution(item)
        return lang.Resolution(issue="设置未变。选项已失效或不匹配，请重新说明。")


def _low_measurement(raw, spec, specs):
    """Require all literal measurements to refer to exactly one threshold."""
    pattern = re.compile("(" + lang._DIGIT + "+) *(" + re.escape(spec.unit) + ")")
    number, rest, downward = None, raw, False
    for match in pattern.finditer(raw):
        if (re.search(r"[-+−－＋.．/%:：~～] *$", raw[:match.start()])
                or re.match(r" *[%％/A-Za-z0-9]", raw[match.end():])
                or any(len(s.unit) > len(spec.unit) and raw.startswith(s.unit, match.start(2))
                       for s in specs.values())):
            return None
        prefix = lang._PREFIX.search(raw[:match.start()])
        if prefix and prefix["relative"]:
            return None
        # As in _amounts, changing the value of an existing low alarm is
        # also a downward condition. A bare high reading is not.
        left = raw[:match.start()]
        if (prefix or lang._REMAINDER.search(left) or lang._ASSIGN.search(left)
                or lang._POST.match(raw[match.end():].lstrip())):
            downward = True
        digits = decimal(match[1] + lang._UNIT, lang._UNIT)
        if not re.fullmatch("[0-9]{1,19}" + lang._UNIT, digits):
            return None
        value = int(digits[:-1])
        if number is not None and value != number:
            return None
        number = value
        rest = _mask(rest, *match.span(), lang._LIMIT)
    if not downward or _unbound_number(rest, specs):
        return None
    return number


def _alternatives(text, review, rules):
    """Offer two *different* possible intentions. Never silently pick one.

    Reuse the resolver's rejection reason, catalogue and quantity grammar.
    A measurement binds only its literal, not the requested comparison.
    A device without a measurement cannot imply a new value.
    """
    if (review is None or review.reason not in ("intent", "quantity") or not text.isprintable()
            or not 0 < len(text) <= 512):
        return ()
    specs = rules.specs
    points = lang._mentions(text, specs)
    if len(points) != 1:
        return ()
    a, b, key = points.pop()
    label = text[a:b]
    if key not in rules.ranges or not lang._safe_label(label) or label.isnumeric():
        return ()
    raw = _mask(text, a, b, lang._POINT)
    spec = specs[key]
    if (any(p.search(raw) for p in (lang._FOREIGN, lang._UNSAFE, lang._ONCE, lang._TEMP))
            or not lang._HINT.search(raw)):
        return ()
    fields = lang._bind_field(raw, {s.field for s in specs.values()})
    if fields and (len(fields) != 1 or next(iter(fields))[2] != spec.field):
        return ()
    if not _unbound_number(raw, specs):
        # A missing quantity for an edit does not turn it into a request to
        # inspect or remove a setting.
        if review.reason != "intent" or lang._CHANGE.search(raw):
            return ()
        return WarningRequest("show", key), WarningRequest("clear", key)
    number = _low_measurement(raw, spec, specs)
    lo, hi = rules.ranges[key]
    if number is None or not lo < number <= hi:
        return ()
    return WarningRequest("set", key, number), WarningRequest("set", key, number - 1)


def offer(text, admitted, rules, *, uncertain=None):
    """Offer exact choices only for an enabled, named owner capability."""
    if not rules.ranges or text.startswith("预警 "):
        return None
    items = build_choices(text, rules.specs) or _alternatives(text, uncertain, rules)
    if not items or len(items) > 2:
        return None
    key = items[0].alias
    if key not in rules.ranges or any(item.alias != key for item in items):
        return None
    spec = rules.specs[key]
    # Keep operator-supplied captions distinct from the visible choices.
    if any(re.search(r"[（）｜]|确认预警", label) for label in (spec.name, key, spec.unit)):
        return None
    lo, hi = rules.ranges[key]
    target = f"{spec.name}（{key}）"
    prompt = ["请核对，以下选项均未执行。"]
    choices = []
    for item in items:
        if item.action == "set" and lo <= item.limit <= hi:
            meaning = f"{target}降至 {item.limit} {spec.unit}或以下时提醒我"
        elif item.action == "show":
            meaning = f"查询{target}的个人预警"
        elif item.action == "clear":
            meaning = f"撤销{target}的个人预警"
        else:
            continue
        # admitted is unique across all inputs in this session, unlike a
        # keyboard's seq. Owner/next-turn/age gates are checked by MeterSession.
        command = f"确认预警 {admitted}-{len(choices) + 1}"
        prompt.append(f"{command} ｜ {meaning}")
        choices.append((command, item))
    if not choices:
        return None
    prompt.append("仅限下一句，45 秒内有效。不选不会改动。")
    return " ".join(prompt), PendingChoice(key, rules.revisions.get(key, 0), tuple(choices))
