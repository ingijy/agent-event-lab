"""Bind an optional reminder to a registered scalar. No authority or I/O.

Match catalogue entries and quantities independently. The unit verifies an
explicit selection. It never selects the source. Only a positive owner
instruction with one unambiguous boundary can be a write proposal.
"""
from dataclasses import dataclass
import re

from .warning_text import WarningRequest, is_warning_request, parse_warning


@dataclass(frozen=True)
class Resolution:
    proposal: WarningRequest | None = None
    issue: str = ""


def _ask(why):
    return Resolution(issue="设置未变。" + why)


# Ordinary readings, scheduled tasks and other people's words are not writes.
_HINT = re.compile(r"提醒|预警|告警|叫我|通知我|提示我|告诉我|喊我|报警|警报|阈值")
_REPORT = re.compile(r"(?:显示|读数|现在|目前|还剩|余下|剩余).{0,18}[0-9]")
_PERSONAL = re.compile(r"提醒|预警|叫我|通知我|提示我|告诉我|喊我|阈值")
_REQUEST = re.compile(r"提醒我|叫我|通知我|告诉我|喊我|提示我|帮我|给我|替我|请|麻烦|记得|我要|我想")
_CHANGE = re.compile(r"(?:[设调改定](?:置)?[为成到在]|[调设改](?:整|置)?一下|设置|加[个一]|新增|新建)")
_CLEAR = re.compile(r"撤[销消掉除回]?|取[消掉]|去掉|删[掉除]?|清[掉除空]|关[闭掉]|移除")
_QUERY = re.compile(r"多少|几|查[看询]?|看一?下|看看|哪[个条]|是什么|设在[哪多]|还?开着吗")
_LOW = re.compile(r"低于|小于|少于|不到|<(?!=)")
_INCLUSIVE = re.compile(r"不超过|不高于|降[至到]|[跌掉]到|≤|<=|(?:仅|还|只)?剩(?:余|下)?|余量为")
_POST = re.compile(r"^(?:[及或以]?(?:以下|以内|更少|更低)|以下|以内)")
_FOREIGN = re.compile(
    r"""["'“”‘’「」『』《》]|转述|引用|原话|说|写着|转告|假[如设]|要是|如果|除非|是否|能否|"""
    r"怎么|如何|解释|翻译|建议|想好|已经|临时|暂时|可能|上次|之前|原来")
_UNSAFE = re.compile(r"原[有始]|原告警|基础|默认|出厂|自带|系统|原配|[他她它]的|别人|同事|所有|全部|全都|我们|大家|一次性|只查一次")
_OTHER = re.compile(r"高于|大于|超过|[≥>]|至少|以上|不低于|多于|升[至到]|[=><≤≥]{2,}")
_CHOICE = re.compile(r"还是|或者|[和与]|以及|同时|另外|然后|并且|再把|但|[；;、/]|也要")
_NEGATIVE = re.compile(r"[没别勿未]|并非|禁止|不(?!超过|高于|到|用了?[，,。！! ]|再需要[，,。！! ])")
_NEED_NAME = "要调哪一台的个人预警？请指明设备名。"
_NEED_AMOUNT = "请给出单个整数和设备登记的单位，并说明低于该值还是等于也提醒。"
_NEED_INTENT = "没有确认这是你本人的操作要求。要改预警，请单独说设备、界限和单位。"
_NO_MIX = "一次只能处理一台设备的一项个人预警。请单独说明要改的那一项。"


def candidate(text):
    """An inexpensive hint, not enough to route a turn to a rule."""
    return bool(0 < len(text) <= 512 and (_HINT.search(text) or _REPORT.search(text)))


def _mentions(text, specs):
    found = set()
    for key, field in specs.items():
        for name in (key, field.name):
            if not name or name not in text:
                continue
            start = 0
            while (pos := text.find(name, start)) != -1:
                end = pos + len(name)
                start = pos + 1
                if ((name[0].isascii() and pos and re.fullmatch("[A-Za-z0-9_-]", text[pos-1]))
                        or (name[-1].isascii() and end < len(text)
                            and re.fullmatch("[A-Za-z0-9_-]", text[end]))):
                    continue
                found.add((pos, end, key))
                if len(found) > 1:
                    return found
    return found


def bound_input(text, specs):
    """Claim only related owner turns. Do not pull literal questions into controls."""
    if is_warning_request(text):
        return True
    if (not candidate(text) or text.startswith(("问 ", "翻译", "请翻译", "解释", "请解释",
                                                "什么是", "如何", "怎么", "查设备 ", "只查一次"))):
        return False
    if _mentions(text, specs):
        return bool(_HINT.search(text) or _REPORT.search(text) and not re.search("[?？]|多少|几", text))
    return bool(re.search(r"个人预警|提前预警|个人提醒|提前提醒", text)
                and (_CHANGE.search(text) or _CLEAR.search(text) or _QUERY.search(text)))


# Every part of a proposed write must be accounted for. Unknown qualifiers
# can change the recipient, source, timing or condition. Never discard them.
# The actor, operation, bound and the registered point may occur in different
# orders. The two sentinels cannot occur in printable owner input.
_TOKEN = re.compile(
    r"[ ,，。！!\x01\x02]+|"
    r"从(?:今|此|现在)(?:往后|以后|开始|起)|现在|以后|"
    r"我(?:想要?|自己|要|的|加的)?|本人|个人|"
    r"请你?|麻烦你?|[帮替给]我|记得|提前|"
    r"只剩下?|还剩下?|剩[下余]?|余量|降[到至]|[跌掉]到|低于|小于|少于|不到|"
    r"不高于|不超过|(?:或|及)?(?:以下|以内|更少|更低)|<=?|≤|"
    r"撤[销消掉除回]|取消|去掉|删[掉除]|关[闭掉]|移除|清[掉除空]|不用了|"
    r"(?:调[整]?|设[置]?|改|定|加)(?:为|成|到|在|个|一个|一下)?|新[增建]|"
    r"提醒|通知|提示|预警|阈值|触发|告诉我|[喊叫]我|"
    r"(?:的)?时候|一下|这[个条]|那[个条]|一[个条]|"
    r"[帮请先把将给的上为在到才就再时发了吧下个点]"
)
_EXTENSION = re.compile(r"[一-龥]{2}(?=提醒|预警|[，,。！!]|$)")


def _covered(text, start, end, spec):
    """Consume the entire utterance, including words on either side of the bound."""
    if not text.isprintable():
        return False
    left, right = text[:start], text[end:]
    # The field is only a valid descriptor attached to the named source.
    for prefix in ("的", ""):
        desc = prefix + spec.field
        if desc and right.lstrip().startswith(desc):
            right = right.lstrip()[len(desc):]
            break
    raw = left + "\x01" + right
    raw = re.sub(r"[0-9]{1,19} *" + re.escape(spec.unit), "\x02", raw)
    pos = 0
    while pos < len(raw):
        token = _TOKEN.match(raw, pos)
        if token:
            pos = token.end()
            continue
        # A registered descriptor can be repeated in the quantity phrase.
        # An unknown two-character purpose is allowed only when anchored
        # to this point and subordinate to the reminder, never as a qualifier.
        related = spec.name + spec.field
        # Repeated quantity names (including partial compounds) are scoped
        # to this point. A point name cannot stand for a free-form clause.
        noun = next((n for n in range(min(8, len(raw)-pos), 1, -1)
                     if (raw[pos:pos+n] in spec.name or raw[pos:pos+n] in spec.field)
                     and raw[pos:pos+n].isalpha()), 0)
        if noun:
            pos += noun
            continue
        term = _EXTENSION.match(raw, pos)
        if (term and term[0][-1] in related and
                (raw[:pos].endswith(("提醒我", "的")) or raw[pos+2:].startswith("提醒"))):
            pos = term.end()
            continue
        if (raw[pos] in related and not raw[pos].isascii() and pos > 0 and
                (raw[pos-1] == "的" or raw[pos-1] == "\x01" or raw[pos-1] in related)):
            pos += 1
            continue
        return False
    return True


def resolve(text, specs):
    """Keep exact commands, then bind roles instead of guessing complete phrases."""
    old = parse_warning(text, specs)
    if old is not None and old.action != "clarify":
        return Resolution(old)
    if len(text) > 512 or not text.isprintable():
        return _ask(_NEED_INTENT)
    if text.startswith("预警 "):
        return _ask(_NEED_AMOUNT)
    matches = _mentions(text, specs)
    if not matches:
        return _ask(_NEED_NAME)
    if len(matches) != 1:
        return _ask("这句话可能指向多个设备。请只用其中一台的唯一代号，单独说明要改的设置。")
    start, end, key = matches.pop()
    field = specs[key]
    # Remove registered names before counting numeric expressions, so a
    # station number in the name is not the user's threshold.
    subject = text[start:end]
    if _FOREIGN.search(subject) or _HINT.search(subject) or _CHOICE.search(subject):
        return _ask(_NEED_INTENT)
    raw = (text[:start] + " " + text[end:]).strip()
    if not _HINT.search(raw):
        return _ask("我把这句当作读数说明。要添加提醒，请说出希望提前通知的界限。")
    if _UNSAFE.search(raw) or not _PERSONAL.search(raw):
        return _ask("只支持本人额外添加的预警。设备原告警不会被更改。")
    if _FOREIGN.search(raw) or _NEGATIVE.search(raw):
        return _ask(_NEED_INTENT)
    if _CHOICE.search(raw):
        return _ask(_NO_MIX)
    numbers = list(re.finditer(r"[0-9]+", raw))
    clear = _CLEAR.search(raw)
    query = _QUERY.search(raw)
    if clear and (numbers or query or _CHANGE.search(raw)):
        return _ask(_NO_MIX)
    if query and not numbers:
        return Resolution(WarningRequest("show", key))
    if re.search(r"[?？]|[吗呢]|不如|能不能|可以|想问", raw):
        return _ask(_NEED_INTENT)
    if not _covered(text, start, end, field):
        return _ask("有一部分条件没能确认。只支持本人的持续低值预警，请单独说设备、界限和单位。")
    if clear:
        return Resolution(WarningRequest("clear", key))
    if len(numbers) != 1 or len(numbers[0][0]) > 19:
        return _ask(_NEED_AMOUNT)
    if not (_REQUEST.search(raw) or _CHANGE.search(raw)):
        return _ask(_NEED_INTENT)
    number, = numbers
    before = raw[:number.start()].rstrip()
    after = raw[number.end():].lstrip()
    if not after.startswith(field.unit) or re.search(r"[-+~±.约近−－]$", before):
        return _ask("请用设备登记的单位和一个准确的非负整数。")
    tail = after[len(field.unit):].lstrip()
    # A unit prefix, e.g. 米 in 米/秒, is not a match.
    if tail and not re.match(r"^(?:[，,。！! ]|时|就|再|才|要|提醒|请|提[示前]|[或及以]|触发|叫|喊|告诉|通知|记得|的话|帮我|吧)", tail):
        return _ask(_NEED_AMOUNT)
    strict = _LOW.search(before)
    inclusive = _INCLUSIVE.search(before)
    post = _POST.match(tail)
    if (_OTHER.search(before.replace("不超过", "").replace("不高于", "").replace("<=", ""))
            or _OTHER.search(tail) or strict and post or "或" in tail and not post):
        return _ask("这里只能设置余量降低时的个人预警。请说明是否包含等于。")
    if strict and strict.end() != len(before):
        return _ask(_NEED_AMOUNT)
    if not (strict or inclusive or post or _CHANGE.search(before)):
        return _ask(_NEED_AMOUNT)
    raw_number = int(number[0])
    limit = raw_number - int(bool(strict))
    if not 0 <= limit <= raw_number <= field.maximum:
        return _ask("数值超出设备量程。请核对原值和单位。")
    return Resolution(WarningRequest("set", key, limit))
