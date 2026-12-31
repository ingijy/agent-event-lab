"""Resolve *complete* measurement requests against a host's public labels.

A name is not an instruction. Only a known grammatical role may consume it.
No live observations, permissions, source keys or model completions enter here.
"""
from collections import defaultdict
import re

from .grounding import _row


# Non-printable role markers cannot occur in a request or public name.
_SITE, _METRIC, _UNIT, _STOCK = "\x01", "\x02", "\x03", "\x04"
_WHEN = r"(?:现在|当前|目前|这会儿|此刻|最近|最新|刚刚?|刚才)"
_REPORT = r"(?:上?报(?:上来|回来|出)?(?:了|的)?|记录的|收到的)"
_TIME = rf"(?:{_WHEN}(?:一次)?的?)?(?:{_REPORT})?"
_PREFIX = r"(?:(?:请问?|麻烦|能否|能不能|可以)(?:你)?[，,]?)?(?:给我|帮(?:我|忙)|替我)?"
_QUERY = r"(?:查|读|报|念|看|说|告诉我|我(?:只)?想知道)(?:看看?|查|一[眼下]|下|个)?"
_FIGURE = r"(?:(?:这|那)(?:一)?个)?(?:数值|数目|读数|数据|数字|数)?"
_HOW = r"(?:多少|几)"
_LEFT = r"(?:还?剩下?|剩余|还有)"
_SUBJECT = rf"(?:{_SITE}(?:那边|这里|这边)?的?[，,]?{_TIME}的?)?{_METRIC}"
# "X in Y" and "Y's X" are different orders of the same declared fields.
_OBJECT = rf"(?:{_SUBJECT}|{_METRIC}[，,]{_SITE}|{_SITE})[，,]?的?"
_AMOUNT = rf"(?:一共|总共)?(?:是|有|为)?{_HOW}{_UNIT}?"
_CURRENT = re.compile(rf"{_PREFIX}(?:{_QUERY})?{_TIME}{_OBJECT}"
                      rf"{_TIME}{_FIGURE}(?:{_LEFT})?{_AMOUNT}")
_COMMAND = re.compile(rf"{_PREFIX}{_QUERY}{_TIME}{_OBJECT}{_TIME}{_FIGURE}")
# A remaining quantity licensed by a declared quantity ending in 余量 can
# occur either side of the count. No such reduction for 已用量 or 余量下限.
_REMAINING = re.compile(rf"{_PREFIX}(?:{_QUERY})?{_TIME}(?:{_SITE}的?[，,]?)?"
                        rf"{_TIME}(?:{_STOCK}的?{_LEFT}{_AMOUNT}|{_LEFT}{_AMOUNT}{_STOCK})")
_ALERT = r"(?:提醒|告警|报警|预警|触发)(?:我)?"
_RULE = re.compile(rf"{_PREFIX}(?:{_QUERY})?{_OBJECT}(?:"
                   rf"(?:要|在)?(?:到|达到|高于|低于|低到|超过|大于|小于|剩下?)?"
                   rf"(?:{_HOW}{_UNIT}?|什么程度|什么条件下|什么时候|何时)"
                   rf"(?:才|就)?会?{_ALERT}|"
                   rf"(?:{_ALERT})?(?:条件|门限|阈值)(?:是?(?:多少|什么|几))?)")
# An open interrogative phrase between a single catalogued role and an
# alert verb can offer a choice. It can never select or authorize a target.
_CONDITION_END = rf"(?:什么|哪种|哪些)[\u3400-\u9fff]{{1,3}}下(?:才|就)?会{_ALERT}"
_SCOPE_QUESTION = re.compile(rf"{_PREFIX}(?:{_QUERY})?(?:{_SITE}|{_METRIC})[，,]?在?{_CONDITION_END}")
_CONDITION_FRAME = re.compile(rf".+{_CONDITION_END}")
_TAIL = re.compile(r"(?:来着|呢|呀|啊|吧|嘛|呗|了)?[。？！?!]*$")
_PICK = re.compile(r"(?:(?:我)?(?:说|指|选|要)的?是?|就选?|是)?"
                   rf"{_METRIC}(?:(?:这|那)(?:一)?(?:个|项|条|边)的?|的)?")
_ID = re.compile(r"[Mm]?[0-9]+")


def may_ask_condition(text):
    """Reserve a possible settings ambiguity for local catalogue resolution."""
    return len(text) <= 256 and bool(_CONDITION_FRAME.fullmatch(_TAIL.sub("", text.strip()).replace(" ", "")))


def _mask(text, fields):
    # Use maximal names. A short label may not carve out a prefix of a
    # longer identifier. A second occurrence remains as evidence of conflict.
    for word, code in sorted(fields, key=lambda p: -len(p[0])):
        if word:
            text = text.replace(word, code, 1)
    return text


def _parts(captions, watches):
    for i, label in enumerate(captions, 1):
        name, site, metric, unit, ok = _row(label, watches[i-1] if watches else "")
        if ok and metric:
            yield i, site, metric, unit


def resolve(text, captions, watches):
    """Return (purpose, full match or None, candidates) or decline.

    This complements the older compact controls. A site or a unit by itself
    must never imply the role of a quantity, even if just one row is visible.
    """
    if (not captions or type(text) is not str or not 0 < len(text) <= 256
            or not text.isprintable() or text.startswith("问 ")):
        return None
    line = _TAIL.sub("", text.strip()).replace(" ", "")
    if not line:
        return None
    matches = defaultdict(dict)
    for i, site, metric, unit in _parts(captions, watches):
        fields = [(site, _SITE), (metric, _METRIC)]
        if len(metric) >= 4 and metric.endswith("余量"):
            fields.append((metric[:-2], _STOCK))
        masked = _mask(line, fields)
        if unit:
            # A short unit can also be part of an ordinary word. Consume
            # it only in the quantity slot, never inside another field.
            masked = re.sub(rf"({_HOW}){re.escape(unit)}",
                            lambda m: m[1] + _UNIT, masked, count=1)
        if _METRIC not in masked and _SITE not in masked and _STOCK not in masked:
            continue
        if _RULE.fullmatch(masked):
            purpose = "condition"
        elif _SCOPE_QUESTION.fullmatch(masked):
            matches["condition"][i] = False
            continue
        elif (_CURRENT.fullmatch(masked) or _COMMAND.fullmatch(masked)
              or _REMAINING.fullmatch(masked)):
            purpose = "current"
        else:
            continue
        matches[purpose][i] = _METRIC in masked or _STOCK in masked
    if len(matches) != 1:
        return None
    purpose, found = next(iter(matches.items()))
    if len(found) == 1 and all(found.values()):
        i = next(iter(found))
        if captions.count(captions[i-1]) == 1:
            return purpose, i, ()
    labels = {captions[i-1] for i in found}
    return purpose, None, tuple(i for i, label in enumerate(captions, 1) if label in labels)


def choice_names(captions, watches, choices, visible):
    """Names that complete one missing dimension of the entire displayed set."""
    if len(choices) < 2 or set(choices) != set(visible):
        return {}
    entries = [(i, site, metric) for i,site,metric,_ in _parts(captions, watches) if i in choices]
    if len(entries) != len(choices):
        return {}
    locations = {s for _,s,_ in entries}
    metrics = {m for _,_,m in entries}
    # The user must be able to supply *one* missing field. Do not make
    # arbitrary catalogue-wide words into commands for mixed menus.
    dimension = 1 if len(metrics) == 1 else 2 if len(locations) == 1 else None
    if not dimension:
        return {}
    options = {}
    for row in entries:
        name = row[dimension]
        if (name in options or not re.fullmatch(r"[\w-]{2,32}", name)
                or _ID.fullmatch(name)):
            return {}
        options[name] = row[0]
    return options


def reply_options(captions, watches, choices, visible):
    """Bind only a verified question, never mere textual similarity.

    The visible menu must describe exactly one missing role. A plain
    number is safe only when the displayed order agrees with the M id.
    """
    if not choices or tuple(visible) != tuple(choices):
        return {}
    names = choice_names(captions, watches, choices, visible)
    if names and tuple(visible) == tuple(range(1, len(visible) + 1)):
        names.update({str(i): i for i in visible})
    return names


def choose(text, options):
    """Recognize an entire choice turn. Refuse ambiguous wrapper boundaries."""
    if not text or len(text) > 64:
        return None
    if text in options:
        return options[text]
    # Preserve names containing a particle; don't split text using a guess.
    matches = {i for name, i in options.items() if not _ID.fullmatch(name)
               and name in text and _PICK.fullmatch(text.replace(name, _METRIC, 1))}
    return next(iter(matches)) if len(matches)==1 else None
