"""Resolve an authenticated owner's current-reading question against public captions only.

The host owns the stable, one-based catalogue, authentication and live read checks.
None leaves the turn with the normal router. A choice never authorizes a read.
"""
from dataclasses import dataclass
import re

from .grounding import ground
from .catalogue import resolve


@dataclass(frozen=True)
class ReadingRequest:
    number: int | None
    choices: tuple[int, ...] = ()
    purpose: str = "current"
    # Only a complete structural question can bind a named follow-up.
    named: bool = False


# A request has a speech act and a subject. Only peel a complete, bounded
# envelope. Finding a public noun somewhere never suffices to read live data.
_NOW = r"(?:现在|目前|当前|此刻|这会儿|实时|最新)"
_LEAD = r"(?:(?:麻烦|请问?|能不能|能否|可以|能)(?:你)?[，, ]*)?(?:帮我|帮忙|给我|替我)?"
_VERB = r"(?:查|看|报|读|念|说|告诉我|我想知道)"
_ACT = _LEAD + _VERB + r"(?:一?下|一眼|一下子|看|查|给我)? *"
_END = re.compile(r"[。？?！!，, ]*([呢啊呀吗嘛吧了么呗])[。？?！! ]*$")
_FRAME = re.compile(_ACT + r"(?P<target>.+)")
_TO = re.compile(_LEAD + r"把(?P<target>.+?)(?:告诉我|报给我|读给我|(?:报|读|念|查)一下)")
# The same request can put the public subject before or after the verb.
# Require the whole remaining clause, never drop a time, negation or action.
_TOPIC_FIRST = re.compile(r"(?P<target>[^，,！？?。]+)[，,] *" + _ACT
                          + r"(?:个)?" + _NOW + r"?的?(?:读数|数值)?")
_QUERY = re.compile(
    _NOW + r"? *(?P<name>.+?) *" + _NOW + r"? *的?"
    r"(?P<reading>读数|数值)? *" + _NOW + r"? *"
    r"(?:(?P<left>还剩下?|剩下|剩余|还有)?(?:是|有)? *"
    r"(?P<ask>多少|几|百分之几) *(?P<unit>[^ ，,？?。]{0,16}))?"
)
_CAPTION = re.compile(r"(.+?)[（(]([^()（）]{1,16})[）)]")
_NUMBER = re.compile(r"(?:查读数 +M?|M)([0-9]+)")
# Spelling variants only. No conversion, rounding or case folding of SI prefixes.
_UNIT = {"％": "%", "℃": "°C", "摄氏度": "°C", "℉": "°F", "华氏度": "°F",
         "升": "L", "毫升": "mL", "千克": "kg", "克": "g"}


def _parts(text):
    match = _CAPTION.fullmatch(text.strip())
    name, unit = match.groups() if match else (text, "")
    return re.sub(r"[的· ]", "", name), _UNIT.get(unit.strip(), unit.strip())


def _match(name, subject, left, unit, quantity):
    """Return 0 for unrelated, 1 for a tentative target, 2 for a constrained one."""
    if name == subject:
        return 2
    if len(subject) < 2:
        return 0
    # Only a host-declared boundary may omit a site. A shared suffix
    # alone could reverse the quantity, e.g. defective versus effective.
    if name.endswith(subject) and not left:
        prefix = name[:-len(subject)]
        if subject[0].isascii() and prefix[-1].isascii() and prefix[-1].isalnum():
            return 0
        return 2 if quantity == subject else 1
    if not name.startswith(subject):
        return 0
    rest = name[len(subject):]
    if subject[-1].isascii() and rest[0].isascii() and rest[0].isalnum():
        return 0  # Never select P10 from a request for P1.
    # The same unit could measure what is used OR what is left. Agreement
    # on a device and its unit alone must not reverse the requested quantity.
    if left:
        # Omitted words after a quantity may qualify it, e.g. a minimum.
        return 2 if re.fullmatch(r"(?:余|剩余|可用)[\u4e00-\u9fff]?", rest) else 1
    # Units describe a dimension, not the role of a value. Unknown roles
    # (including limits and totals) remain choices even on a single device.
    if unit and (rest == "余" + unit or
                 rest == "温度" and unit in ("°C", "°F", "度") or
                 rest == "转速" and unit in ("转/分", "rpm")):
        return 2
    return 1


def reading_request(text: str, captions: tuple[str, ...], watches=()) -> ReadingRequest | None:
    """Use raw Watch.caption strings in session order, without keys, limits or values."""
    if (not captions or isinstance(captions, str) or type(text) is not str
            or not 0 < len(text) <= 256 or not text.isprintable()):
        return None
    line = re.sub(" +", " ", text.strip().rstrip("。？?").strip())
    options = tuple(range(1, len(captions) + 1))
    if line == "查读数":
        return ReadingRequest(None, options)
    if match := _NUMBER.fullmatch(line):
        digits = match[1]
        if not digits.startswith("0") and int(digits) <= len(captions):
            return ReadingRequest(int(digits))
        return ReadingRequest(None, options)
    if line.startswith("问 "):
        return None
    line = _END.sub("",line).strip()
    # A comma can mark the topic boundary before a numeric question. Keep
    # every other clause intact, including additional actions and time ranges.
    line = re.sub(r"(?:呢)?[，,] *(?=(?:是|有)?(?:几|多少|百分之几))", " ", line, count=1)
    command = _TO.fullmatch(line) or _FRAME.fullmatch(line) or _TOPIC_FIRST.fullmatch(line)
    phrase = command["target"].strip() if command else re.sub(r"^请问[，, ]*", "", line)
    # An omitted measurement never selects even a single-entry catalogue.
    if re.fullmatch(_NOW + r"?的?(?:读数|数值)(?:是?多少|是?几)?",phrase):
        return ReadingRequest(None, options)
    match = _QUERY.fullmatch(phrase)
    if not match or not (command or match["ask"] or match["reading"]):
        return None
    raw = match["unit"] or ""
    if match["ask"] == "百分之几":
        if raw:
            return None
        raw = "%"
    return _resolve(match["name"], captions, watches, raw, match["left"])


def _resolve(phrase, captions, watches, raw="", left=False):
    """Identify a target, independent of what will be shown for it."""
    subject, written = _parts(re.sub(_NOW + "的", "", phrase, count=1))
    if not subject:
        return None
    unit = _UNIT.get(raw, raw)
    if written and unit and written != unit:
        return None
    unit = written or unit
    entries = [_parts(label) for label in captions]
    # An unrecognised tail could be a second request, a time interval or prose.
    if unit and unit != "度" and unit not in {u for _, u in entries}:
        return None
    candidates, related = [], []
    for i, (name, measure) in enumerate(entries, 1):
        location, marker, tail = captions[i-1].rpartition("·")
        quantity = _parts(tail.strip())[0] if marker and location.strip() else ""
        strength = _match(name, subject, left, unit, quantity)
        if strength:
            related.append(i)
            if not unit or measure == unit or unit == "度" and measure in ("°C", "°F", "°"):
                candidates.append((i, strength))
    # The outer utterance has already established a request. Match
    # the entire noun phrase, never an excerpt supplied by a provider.
    # Omitted quantity or location still uses the conservative rules above.
    evidence = ground(phrase.strip(), captions, watches)
    if (not related and not left and evidence.matched
            and (not unit or entries[evidence.matched-1][1] == unit)):
        return ReadingRequest(evidence.matched)
    if len(candidates) == 1 and candidates[0][1] == 2:
        return ReadingRequest(candidates[0][0])
    if related:
        return ReadingRequest(None, tuple(i for i, _ in candidates) or tuple(related))
    return None


_SIGNAL = r"(?:告警|报警|提醒|预警)"
_RULE = r"(?:" + _SIGNAL + r"(?:线|值)|" + _SIGNAL + r"?的?(?:条件|阈值|门限))"
_RULE_NUMBER = re.compile(r"条件 +M?([1-9][0-9]{0,8})")
_RULE_QUERY = re.compile(
    r"(?P<target>.+?)的? *(?:"
    + _RULE + r"(?:是?(?:什么|多少|几))?"
    r"|(?:在)?(?:什么条件下|什么时候|何时)(?:才|就)?会?" + _SIGNAL +
    r"|(?:要)?(?:大于|小于|超过|高于|低于|达到|到)?(?:多少|几)"
    r"(?P<unit>[^ ，,。？?]{0,12}?)(?:才|就)?会?" + _SIGNAL + r")"
)


def fact_request(text, captions, watches=()):
    """Resolve the purpose once. A tentative compact hint is never a named menu."""
    if not captions or type(text) is not str or len(text) > 256 or not text.isprintable():
        return None
    line = text.strip().rstrip("？?。")
    # 么 in 什么 is part of the question, not a final particle.
    if not line.endswith("什么"):
        line = _END.sub("", line).strip()
    if number := _RULE_NUMBER.fullmatch(line):
        return ReadingRequest(int(number[1]), purpose="condition")
    lead = _FRAME.fullmatch(line) or _TO.fullmatch(line)
    phrase = lead["target"].strip() if lead else re.sub(r"^请问[，, ]*", "", line)
    if rule := _RULE_QUERY.fullmatch(phrase):
        match = _resolve(rule["target"], captions, watches, rule["unit"] or "")
        compact = (ReadingRequest(match.number, match.choices, "condition")
                   if match else None)
    else:
        compact = reading_request(text, captions, watches)
    if compact and compact.number is not None:
        return compact
    if selection := resolve(text, captions, watches):
        purpose, index, group = selection
        if compact and compact.purpose == "condition":
            if (purpose, index, group) != ("condition", None, compact.choices):
                return compact
        return ReadingRequest(index, group, purpose, named=bool(group))
    return compact


def reading_hint(text, captions):
    """Rank public targets for clarification only. Never read a suggested one.

    Distinctive character pairs survive inflection and missing modifiers.
    An alphabetic identifier is a single token (so e.g. P20 never means P2).
    No cached value, recent success or grant is allowed to break a tie.
    """
    if not captions or type(text) is not str or not 0 < len(text) <= 256:
        return ()
    def tokens(s):
        return set(re.findall(r"(?=([\u3400-\u9fff]{2}))", s))
    def pairs(s):
        return tokens(s) | {p for p in re.findall(r"[A-Za-z0-9_]+", s) if len(p) >= 2}
    asked = pairs(re.sub(r"[的· ]","",text))
    ranked = [len(asked & pairs(_parts(name)[0])) for name in captions]
    top = max(ranked,default=0)
    if top:
        return tuple(i for i,r in enumerate(ranked,1) if r==top)
    if re.search(r"读数|测点|数值|测量|(?:现在|目前|当前).{0,3}(?:多少|几)[？?。]?$",text):
        return tuple(range(1,len(captions)+1))
    return ()
