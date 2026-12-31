"""Interpret one trusted owner turn. No device state, authority or I/O here."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class WarningRequest:
    action: str
    alias: str | None = None
    limit: int | None = None


_UNCLEAR = WarningRequest("clarify")
_LABEL = r"(?:个人预警|预警|提前提醒)"
_DIR = r"(?:降到|降至|低于|小于|不超过|<=|≤|<)"
_EDIT = r"(?:改|设|调)(?:成|为|到)"
_VERB = r"(?:撤销|取消|查看|查询)"
_END = r"(?:提前提醒我|提醒我|预警)"
_CODE = re.compile(r"预警 +([^ ]+) +(.+)")
_NAMED = re.compile(rf"({_VERB}) *(.+?){_LABEL}")
_SHOW = re.compile(rf"(.+?){_LABEL} *(?:是)?(?:多少|几)")
_SET = re.compile(rf"(?:把|将)? *(.+?){_LABEL} *{_EDIT} *(.+)")
_CROSS = re.compile(rf"(.+?)({_DIR}.*)")
_BOUND = re.compile(rf"({_DIR})? *([0-9]{{1,19}})(?![0-9]) *(.+)")
# Reserved speech acts cannot be hidden inside a catalogue name. A matching
# alias, a shorter matching point, or a matching unit never breaks a tie.
_RISK = re.compile(
    r"不|别|勿|没|未|禁止|取消|撤销|如果|假如|假设|要是|只有|除非|是否|能否|"
    r"说|转述|引用|写着|告诉|建议|问|希望|提醒|预警|同时|并且|或者|以及|然后|"
    r"低于|高于|超过|降到|降至|小于|大于|[<>≤≥=]"
)
_PUNCT = re.compile("[，,。；;：:？！?!、‘’“”「」『』《》\"'`]")


def is_warning_request(text) -> bool:
    """Claim warning-shaped requests only. An explicit ordinary question wins."""
    if type(text) is not str or not 0 < len(text) <= 2000 or not text.isprintable():
        return False
    s = text.strip()
    if s.startswith(("问 ", "翻译", "请翻译", "解释", "请解释", "什么是", "如何", "怎么")):
        return False
    if re.match(rf"预警 +[^ ]+ +(?:{_VERB}|{_DIR}|[0-9<>≥=])", s):
        return True
    if re.search(_LABEL, s):
        if (re.search(rf"{_LABEL} *(?:{_EDIT}|是?多少|是?几)", s)
                or re.search(rf"{_VERB}.+{_LABEL}", s)):
            return True
    # A bare number, an ordinary device read or a global toggle is not a rule.
    if re.search(_END, s) and re.search(rf"{_DIR}|高于|大于|超过|[>≥]", s):
        return True
    return bool(re.search(r"[0-9].*就提前提醒我", s))


def _resolve(subject, specs, mode):
    subject = subject.strip()
    if not subject or _RISK.search(subject):
        return None
    targets = {subject}
    if mode == "named" and subject.endswith("的"):
        targets.add(subject[:-1].rstrip())
    matches = set()
    for alias, spec in specs.items():
        names = {alias}
        if mode != "code":
            for name in (alias, spec.name):
                names.update((name, name + spec.field, name + "的" + spec.field,
                              name + " " + spec.field))
        if targets & names:
            matches.add(alias)
    if len(matches) != 1:
        return None
    # A compound label identical to a conjunction of two real points is unsafe.
    if mode != "code":
        names = set(specs) | {spec.name for spec in specs.values()}
        for target in targets:
            for conjunction in re.finditer("[和与或及]", target):
                if (target[:conjunction.start()].strip() in names
                        and target[conjunction.end():].strip() in names):
                    return None
    return next(iter(matches))


def parse_warning(text, specs) -> WarningRequest | None:
    """Translate one complete clause to a proposal. Never authorize or apply it."""
    if not is_warning_request(text):
        return None
    s = text.strip()
    question = s.endswith(("?", "？"))
    if s[-1] in "。!?！？":
        s = s[:-1].rstrip()
    if not s or len(s) > 512 or _PUNCT.search(s):
        return _UNCLEAR
    s = re.sub(r"^(?:请|麻烦)?(?:帮我)? *", "", s, count=1)
    mode, bound = "named", None
    if match := _CODE.fullmatch(s):
        mode = "code"
        target, op = match.groups()
        if op in ("撤销", "查看"):
            action = "clear" if op == "撤销" else "show"
        else:
            action, bound = "set", op
    elif match := _SHOW.fullmatch(s):
        target, action = match[1], "show"
    elif match := _NAMED.fullmatch(s):
        target = match[2]
        action = "clear" if match[1] in ("撤销", "取消") else "show"
    elif match := _SET.fullmatch(s):
        target, bound = match.groups()
        action = "set"
    elif match := _CROSS.fullmatch(s):
        target, bound = match.groups()
        mode, action = "cross", "set"
    else:
        return _UNCLEAR
    if question and action != "show":
        return _UNCLEAR
    alias = _resolve(target, specs, mode)
    if alias is None:
        return _UNCLEAR
    if action != "set":
        return WarningRequest(action, alias)
    quantity = _BOUND.fullmatch(bound)
    if not quantity or (not quantity[1] and mode != "named"):
        return _UNCLEAR
    direction, digits, tail = quantity.groups()
    spec = specs[alias]
    # Consume the registered unit first. A suffix like 时 may be part of a unit.
    if not tail.startswith(spec.unit):
        return _UNCLEAR
    remainder = tail[len(spec.unit):].strip()
    if mode == "cross":
        if not re.fullmatch(rf"(?:时 *)?(?:就 *)?{_END}", remainder):
            return _UNCLEAR
    elif remainder:
        return _UNCLEAR
    raw = int(digits)
    limit = raw - int(direction in ("低于", "小于", "<"))
    if not 0 <= limit <= raw <= spec.maximum:
        return _UNCLEAR
    return WarningRequest("set", alias, limit)
