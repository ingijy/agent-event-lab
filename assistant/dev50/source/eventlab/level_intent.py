"""Resolve one owner's low-level warning request against a host catalogue.

No grants, previous texts or device readings live here. The session controls
who may answer, when, and whether a resulting proposal may take effect.
"""
from dataclasses import dataclass
import re

from . import trigger_clause
from .level_amount import Boundary, decimal
from .rule_scope import _CONFIG, _WHAT, request_before_reason, setting_question, standing
from .warning_text import WarningRequest, is_warning_request, parse_warning


@dataclass(frozen=True)
class Missing:
    point: str | None = None
    bound: Boundary | None = None
    # A named quantity is a constraint on the next choice, never a device ID.
    field: str | None = None

    def __post_init__(self):
        if ((self.point is None) == (self.bound is None)
                or self.field is not None and self.bound is None):
            raise ValueError("a follow-up needs exactly one field")


@dataclass(frozen=True)
class Review:
    """Reason and required information only. Never an executable continuation."""
    reason: str
    needs: tuple[str, ...]
    operation: str | None = None


@dataclass(frozen=True)
class Resolution:
    proposal: WarningRequest | None = None
    issue: str = ""
    missing: Missing | None = None
    review: Review | None = None


LIFETIME = 45000
# An inert, replayable control. A rejected reply retains no target or amount.
NO_OFFER = "预警答复尚无已送达的补问"
_POINT_REPLY = re.compile(r"^(?:预警)?设备是 *")
_BOUND_REPLY = re.compile(r"^(?:界限|提醒线|预警线)是 *")
_NEED_NAME = "请指明一台已登记设备的名称或唯一代号。"
_NEED_BOTH = "还缺设备和完整界限。请一起说明设备、低于或不超过、整数和登记单位。"
_NEED_INTENT = "没有确认这是你本人的操作要求。请单独说明要查、撤销还是设置哪台设备的个人预警。"
_NO_MIX = "一次只处理一台设备的一项个人预警，请单独说明要改的那一项。"
_SCOPE = "还有条件、字段或收件人没有确认。请只说明本人的持续低值预警。"


def _ask(why, missing=None, *, reason="intent", needs=("operation",)):
    if missing is not None:
        reason = "incomplete"
        needs = ("comparison", "integer", "unit") if missing.point else ("device",)
    review = Review(reason, needs, "set" if missing is not None else None)
    return Resolution(issue="设置未变。" + why, missing=missing, review=review)


def _one_time():
    return _ask("单次条件不能改为持续预警。若要长期提醒，请单独说明设备和界限。",
                reason="one_time", needs=("duration",))


def _amount_issue(spec):
    subject = (f"「{spec.name}」的{spec.field}用「{spec.unit}」。" if spec else "")
    return _ask(subject + "请重新说明完整要求，给出低于或不超过、一个非负整数和登记单位。",
                reason="quantity", needs=("comparison", "integer", "unit"))


def _propose(point, bound, specs):
    spec = specs.get(point)
    if spec is None:
        return _ask(_NEED_NAME)
    if spec.unit != bound.unit:
        return _amount_issue(spec)
    limit = bound.limit(spec)
    if limit is None:
        return _ask("数值超出设备量程。请核对原值和单位。", reason="range", needs=("integer",))
    return Resolution(WarningRequest("set", point, limit))


_REVISION = "预警续改 "


@dataclass(frozen=True)
class Revision:
    point: str
    number: int


def reply_kind(text):
    if text.startswith("确认预警"):
        return "choice"
    if text.startswith(_REVISION):
        return "revision"
    if text == NO_OFFER:
        return "unbound"
    if _POINT_REPLY.match(text):
        return "point"
    if _BOUND_REPLY.match(text):
        return "bound"
    return None


# Labels, quantities and units are consumed as complete spans. None of these
# placeholders can be supplied by a printable owner turn or a MeterSpec.
_POINT, _FIELD, _UNIT, _LIMIT = "\x01", "\x02", "\x03", "\x04"
_DIGIT = r"[0-9０-９零〇一二两三四五六七八九十百千]"
_WORD = re.compile("[A-Za-z0-9_-]")


def _labels(text, entries):
    """Reject overlapping references too. Never choose by length or by unit."""
    found = set()
    for label, key in entries:
        if not label:
            continue
        start = 0
        while (pos := text.find(label, start)) != -1:
            end = pos + len(label)
            start = pos + 1
            if ((label[0].isascii() and pos and _WORD.fullmatch(text[pos-1]))
                    or (label[-1].isascii() and end < len(text) and _WORD.fullmatch(text[end]))):
                continue
            found.add((pos, end, key))
            if len(found) > 1:
                return found
    return found


def _mentions(text, specs):
    return _labels(text, ((name, k) for k, s in specs.items() for name in (k, s.name)))


def _resource_forms(field):
    """Inflect a registered remaining-count expression, never an arbitrary substring."""
    yield field
    m = re.fullmatch(r"剩余(?:的)?([一-龥]{2,16})|([一-龥]{2,16})余量", field)
    if not m:
        return
    resource = m[1] or m[2]
    if (not _safe_label(resource) or _DIRECTION.search(resource)
            or _QUERY.search(resource) or _CHANGE.search(resource)
            or re.search("[你我他她们这那任或各每与和只再当都才时除内外]|[年月周日天点钟次]$", resource)):
        return
    yield resource
    # "剩余" can itself introduce a comparison. Consume it with the noun
    # only when they are contiguous in the original expression.
    yield "剩余" + resource
    yield resource + "余量"


def _bind_field(raw, fields):
    """Return full registered fields. Contained spellings of *one* field count once."""
    matches = set()
    for field in fields:
        for spelling in set(_resource_forms(field)):
            spans = _labels(raw, ((spelling, field),))
            if len(spans) > 1:
                return spans
            matches.update(spans)
    # If different catalogue fields could have given the same short name,
    # choosing by length, order or compatible units could change the target.
    if len({m[2] for m in matches}) != 1:
        return matches
    return {part for part in matches if not any(
        a <= part[0] and b >= part[1] and (a, b) != part[:2] for a, b, _ in matches
    )}


def _mask_unit(text, unit):
    # The first character of a unit can itself be a numeral, e.g. 千瓦时.
    return re.sub(r"(?<=" + _DIGIT + r") *" + re.escape(unit), _UNIT, text)


def _reply_bound(raw, field, unit, labels):
    """Use the same comparison as the first turn. No free text around it."""
    # A registered name can coincide with a comparator, unit or numeral.
    # Check before normalizing any of those spans.
    if _labels(raw, ((x, x) for x in labels)):
        return None
    parsed = _quantity(raw, unit, reply=True)
    if not parsed:
        return None
    bound, rest = parsed
    left, _, right = rest.partition(_LIMIT)
    if not re.fullmatch(r" *(?:(?:的)?时候|时)?", right):
        return None
    subject = left.strip()
    if subject:
        forms = set(_resource_forms(field))
        if ((subject not in forms and subject.removesuffix("为").rstrip() not in forms)
                or not _safe_label(field) or _QUERY.search(field) or _PREFIX.search(subject)):
            return None
    return bound


def short_reply(text, labels, measure):
    """Spell out one registered name or comparison. Grants stay with the session."""
    if (not 0 < len(text) <= 509 or not text.isprintable() or reply_kind(text)
            or text.startswith(("问 ", "改答 "))):
        return None
    raw = text.strip().removesuffix("。").rstrip()
    if not raw or raw.endswith("。") or re.search("[?？]", raw):
        return None
    if isinstance(measure, Revision):
        return _REVISION + raw if trigger_clause.correction_candidate(raw) else None
    if (measure is None and raw not in labels and raw.startswith("是")
            and not _labels(raw[:1], ((label, label) for label in labels))):
        tail = raw[1:].lstrip()
        if tail in labels and len(_labels(raw, ((label, label) for label in labels))) == 1:
            raw = tail
    if measure is None and raw not in labels:
        # Only the owner's own correction can introduce one exact label.
        raw = re.sub(r"^我(?:说|指)的是 *", "", raw, count=1)
    if raw in labels:
        if (measure is None and _safe_label(raw)
                and not _DIRECTION.search(raw) and not _QUERY.search(raw)):
            return "设备是" + raw
        return None
    if measure is not None and _reply_bound(raw, *measure, labels) is not None:
        return "界限是" + raw
    return None


def _amend(last, text, specs):
    """The subject may be omitted only for an explicit reference to the last rule."""
    denied = _ask("未确认要修改刚才的个人预警。请重新说明设备、界限和单位。")
    if last.point not in specs or not text.startswith(_REVISION):
        return denied
    raw = text[len(_REVISION):]
    if not trigger_clause.correction_candidate(raw):
        return denied
    names = _mentions(raw, specs)
    if names:
        if len(names) != 1:
            return denied
        start, end, key = names.pop()
        if key != last.point or not _safe_label(raw[start:end]):
            return denied
        raw = raw[:start] + _POINT + raw[end:]
    spec = specs[last.point]
    fields = _bind_field(raw, {spec.field})
    if fields:
        if len(fields) != 1:
            return denied
        a, b, field = fields.pop()
        if not _safe_label(field):
            return denied
        raw = raw[:a] + _FIELD + raw[b:]
    parsed = _quantity(raw, spec.unit, reply=True)
    if not parsed or not trigger_clause.correction(parsed[1]):
        return denied
    return _propose(last.point, parsed[0], specs)


def complete(gap, text, specs):
    if gap is None:
        return _ask("当前没有可接续的预警请求。请重新说明设备、界限和单位。")
    if not 0 < len(text) <= 512 or not text.isprintable():
        return _ask(_NEED_INTENT)
    text = text.strip().removesuffix("。").rstrip()
    if isinstance(gap, Revision):
        return _amend(gap, text, specs)
    if gap.bound is not None and (m := _POINT_REPLY.match(text)):
        subject = text[m.end():]
        found = _mentions(subject, specs)
        if len(found) == 1:
            start, end, key = found.pop()
            if start == 0 and end == len(subject) and _safe_label(subject):
                if gap.field is not None and gap.field != specs[key].field:
                    return _ask("设备的登记字段与上句不同。请重新说明设备、字段和界限。")
                return _propose(key, gap.bound, specs)
        return _ask(_NEED_NAME + "请重新说完整预警。")
    if gap.point in specs and (m := _BOUND_REPLY.match(text)):
        spec = specs[gap.point]
        labels = (x for k, s in specs.items() for x in (k, s.name))
        bound = _reply_bound(text[m.end():], spec.field, spec.unit, labels)
        if bound is None:
            return _amount_issue(spec)
        return _propose(gap.point, Boundary(bound.number, spec.unit, bound.strict), specs)
    return _ask("补充内容与上句缺少的项目不同。请重新说明设备、界限和单位。")


_ALERT = r"(?:提醒|预警|叫我|通知我|提示我|告诉我|喊我|提[个下]醒|阈值)"
_HINT = re.compile(_ALERT + r"|告警|报警|警报|发消息|(?:通知|提示)(?=.{0,12}(?:设|调|改|界限|警报))")
_REPORT = re.compile(r"(?:显示|读数|现在|目前|还剩|余下|剩余).{0,18}" + _DIGIT)
_REQUEST = re.compile(r"提醒我|叫我|通知我|告诉我|喊我|提示我|[帮给替]我|请|麻烦|记得|我要|我想")
_CHANGE = re.compile(r"[调设改定](?:整|置)?(?:为|成|到|在|一下)|设置|添加|新[增建]|"
                     r"[开加设定](?:一?个|一条|(?= *(?:个人|提前)?(?:预警|提醒)))")
_CLEAR = re.compile(r"撤[销消掉除回]|取消|去掉|删[掉除]|清[掉除空]|关[闭掉]|移除|退[订掉]|停[掉了]|不用了|不再需要了")
_QUERY = re.compile(r"多少|几|查[看询]?|看一?下|看看|哪[个条]|是什么|设在[哪多]|还?开着吗")
_FOREIGN = re.compile(
    r"""["'“”‘’「」『』《》]|转述|引用|原话|说|写着|转告|假[如设]|要是|如果|除非|是否|能否|"""
    r"怎么|如何|解释|翻译|建议|想好|已经|临时|暂时|可能|上次|之前|原来")
_UNSAFE = re.compile(r"原[有始]|原告警|基础|默认|出厂|自带|系统|原配|[他她它]的|别人|同事|所有|全部|全都|我们|大家|"
                     r"(?P<once>一次性|只查一次)")
_NEGATIVE = re.compile(r"[没别勿未]|并非|禁止|不(?!超过|高于|到|用了(?:[，,。！! ]|$)|再需要了(?:[，,。！! ]|$))")
_POLITE = re.compile(r"(?:能不能|可不可以|可以|能)(?= *(?:请|帮我|给我|替我|叫我|喊我|提醒我|通知我|告诉我))")
_TAG = re.compile(r"[，, ]*(?:好|行|可以)吗[？?]?$")
_FINAL = re.compile(r"[嘛吗呀呢啊吧]?[？?。！!]?$")
_STRICT = r"(?:[低小少]于|不到|不足|<(?!=))"
_REMAINING = r"[仅还只]?剩[余下]?"
_INCL = r"(?:不(?:超过|[高大多]于)|[低小少]于或?等于|降[至到]|[跌掉]到|≤|<=)"
_DIRECTION = re.compile("|".join((_STRICT, _INCL, _REMAINING, r"比(?= *" + _DIGIT + ")")))
_PREFIX = re.compile(r"(?:" + _REMAINING + r" *)?(?:(?P<strict>" + _STRICT +
                     r")|" + _INCL + r"|(?P<relative>比)) *$")
_REMAINDER = re.compile(_REMAINING + r" *$")
_POST = re.compile(r" *(?:[及或]?(?:以下|以内)|[及或]更[少低])")
_ASSIGN = re.compile(r"[设调改定](?:置|整)?[为成到在] *$")
# A classifier between a creation verb and a policy noun counts policies,
# even when a registered device uses that same classifier as its unit.
_ARTICLE = re.compile(r"(?<=[开加设定置])一[个条](?= *(?:\x02|(?:个人|提前)?(?:提醒|预警)))")
# A vague low state is only a reason to ask for the whole boundary. Do not
# remove it from a completed write, a cancellation or a query.
_LOW = r"(?:[偏过太]?[低少]|不足|不够|[快将]?要?[用耗][完尽]|[快将]要?没)"
_LOW_STATE = re.compile(r"(?<=[\x01\x02]) *" + _LOW + r"(?= *[的时就了，,]| *" + _ALERT + ")")
_ALWAYS = re.compile(r"[,，] *(?:一直|持续|长期) *(?:开着|生效|有效)?[。！!]? *$")
_ONCE = re.compile(r"(?:一|1|１)(?:次|回)")
_TEMP = re.compile(r"(?:暂时|临时|限[定于]|[今明本这下][天晚周月班]|到.{1,12}为止)")
_BY = re.compile(r"(?:比.{1,12}[低高多少大小]|[调增减升降][低高少多]?)(?= *" + _DIGIT + ")")
_PRESENT = re.compile(r"(?<=提醒|预警)(?:[还仍]在|[还仍]?(?:开着|有效))吗[?？。]?$")
# A completed action can precede its grammatical object.
_FINISHED = re.compile(r"(?:" + _CHANGE.pattern + "|" + _CLEAR.pattern + "|" + _LOW +
                       "|" + _LIMIT + r"|[设调改定加开撤关停]) *了(?! *的?时)")


def _safe_label(label):
    return not any(p.search(label) for p in (_NEGATIVE, _HINT, _FOREIGN, _UNSAFE, _CLEAR, _REQUEST))


def _setting_query(text):
    # A question about an existing setting may never say "remind".
    # It still needs a registered point and an explicit operation.
    return re.search(_CONFIG, text) and re.search(_WHAT, text)


def candidate(text):
    return bool(0 < len(text) <= 512 and (reply_kind(text) or _HINT.search(text)
                                         or _REPORT.search(text) or _setting_query(text)))


def names_point(text, specs):
    """An explicit registered unit outranks a generic word such as 'reminder'."""
    return bool(_mentions(text, specs))


def bound_input(text, specs):
    """Route only catalogue-related owner turns. Ordinary questions stay chat."""
    if is_warning_request(text) or reply_kind(text):
        return True
    if (not candidate(text) or text.startswith(("问 ", "翻译", "请翻译", "解释", "请解释",
                                                "什么是", "如何", "怎么", "查设备 ", "只查一次"))):
        return False
    if _mentions(text, specs):
        return bool(_HINT.search(text) or _setting_query(text) or _REPORT.search(text) and not re.search("[?？]|多少|几", text))
    return bool((_HINT.search(text) and _REQUEST.search(text)
                 and (_DIRECTION.search(text) or _CHANGE.search(text) or _POST.search(text)))
                or (re.search(r"个人预警|提前预警|个人提醒|提前提醒", text)
                    and (_CHANGE.search(text) or _CLEAR.search(text) or _QUERY.search(text))))


# Each branch must account for every remaining word. Unknown quantities,
# recipient names and restrictions cannot be eaten as partial device names.
_TOKEN = re.compile(
    r"[ ,，。！!\x01\x02\x04]+|"
    r"从(?:今|此|现在)(?:往后|以后|开始|起)|现在|以后|"
    r"我(?:想要?|自己|要|的)?|本人|个人|余量|(?:加|订|设)的|"
    r"请你?|麻烦你?|[帮替给]我|帮忙|记得|提前|"
    r"(?:" + _CLEAR.pattern + r")|就此|"
    r"(?:调[整]?|设[置]?|改|定|加|开)(?:为|成|到|在|一?个(?!人)|一下)?|添加|新[增建]|"
    r"提醒线?|通知|提示|预警线?|阈值|触发|告诉我|[喊叫]我|提[个下]醒|发消息|"
    r"(?:的)?时候|一旦|一下|一声|这[个条]|那[个条]|一[个条]|往[前后](?=调|挪)|挪一下|"
    r"[先帮请把将给的上在才就再时发了吧]"
)


def _covered(text):
    if re.search(r"(?:把|将|给|帮|才|再|就|(?<!触)发|的|一旦)[ ,，。！!]*$", text):
        return False
    pos = 0
    while pos < len(text):
        part = _TOKEN.match(text, pos)
        if not part:
            return False
        pos = part.end()
    return True


def _ask_setting(raw, spec):
    """A quantity question is a read, not a proposed numeric change.

    Treat an interrogative as the object of the comparison. It binds to
    the *registered unit*. A mixed change, an amount, a history request
    or a direction to disclose the answer to someone else is ineligible.
    """
    if (not spec or _CLEAR.search(raw) or re.search(_DIGIT,raw.replace("一下",""))
            or re.search(r"或者|还是|对比|比较|过去|记录|历史|昨天|上周|之前|转发|转给|发给|给他|给她|他人|其他|代为|替别人",raw)):
        return False
    count = re.search(r"(?:多少|几) *"+re.escape(spec.unit),raw)
    if not count or len(re.findall(r"多少|几",raw)) != 1:
        return False
    # A scoped present-tense personal query can contain both a direction
    # and an assignment verb, e.g. "现在设在低于多少伏时通知我".
    left, right = raw[:count.start()],raw[count.end():]
    comparison = _PREFIX.search(left) or _REMAINDER.search(left)
    if comparison:
        left = left[:comparison.start()]
    left = re.sub(r"(?:设(?:置)?(?:成|到|为|在|的是)?|是) *$", "", left)
    subject = left + right
    if re.search(r"[?？]",subject[:-1]) or _CHANGE.search(subject) or _DIRECTION.search(subject):
        return False
    if not re.search(_ALERT,subject):
        return False
    subject = _QUERY.sub("",subject)
    form = re.sub(r"(?:(?:会|能)?(?:收到|得到)|我?自己设的|你?会|来着|现在|条件|规则)", "", subject)
    # Only a request to look, with no device or additional operation,
    # may be a separate introductory clause.
    intro, _, sentence = form.partition("，")
    if sentence and re.fullmatch(r"(?:请|麻烦)?(?:帮我|给我|替我)(看|查|瞧|瞅)\1",intro):
        form = sentence
    return _covered(form.rstrip("？?吗呢。 "))


def _described(raw, spec):
    """A device noun must occupy a quantity or reminder-title slot.

    A registered name can include the measured resource. Only allow a
    partial noun in a grammatical slot tied to that name. Never discard
    a free-standing suffix or let an unrelated name eat another clause.
    """
    if not spec or raw.count(_POINT) != 1:
        return raw
    cmp = r"(?= *(?:一旦|在|为|" + _DIRECTION.pattern + r"|" + _ALERT + r"))"

    def subject(match):
        noun = match["name"]
        if (_safe_label(noun) and (noun == spec.field or noun in spec.name)
                and (len(noun) >= 2 or "余" + noun in spec.name)):
            return match["left"] + _FIELD
        return match[0]

    # Bind a quantity before a comparator, after the device or an edit verb.
    lead = r"(?P<left>" + _POINT + r" *|(?:设|改|调)[成到为] *|[，,] *)"
    raw = re.sub(lead + r"(?:剩[余下]的|上?的?) *(?P<name>[一-龥]{1,12}?)" + cmp, subject, raw)

    def title(match):
        noun = match[0][1:]
        if "余" + noun in spec.name and _safe_label(noun):
            return _FIELD
        return match[0]

    # A resource described by a compound name can be referenced in
    # its quantity slot. Only bind nouns in the registered point name.
    # Unlike an arbitrary prefix, a valid descriptor must lie between
    # the one named source and a low comparison or warning title.
    def amount(match):
        word = match["noun"]
        if (word in spec.name and _safe_label(word)
                and not re.search(r"[你我他她它这那不没上下或每次期间]", word)):
            return match["source"] + _FIELD
        return match[0]

    reference = r"(?P<source>" + _POINT + r" *的? *)"
    relative = r"(?:余|剩[余下]的?)"
    raw = re.sub(reference + relative + r"(?P<noun>[一-龥]{1,4}?)" + cmp, amount, raw)
    # A named replenishment is a reminder title, never a second action.
    return re.sub(r"补[一-龥](?=提醒)|(?<=提醒我)补[一-龥](?=[。！! ]*$)", title, raw, count=1)


def _quantity(raw, unit, *, reply=False):
    """One exact quantity with an adjacent comparison; keep all other words."""
    raw = decimal(_mask_unit(raw, unit), _UNIT)
    if raw.count(_UNIT) != 1:
        return None
    amount = re.search(r"(?<![0-9])([0-9]{1,19})" + _UNIT, raw)
    if not amount:
        return None
    left, right = raw[:amount.start()], raw[amount.end():]
    # In a counted noun phrase the (already bound) resource lies
    # between the unit and the suffix comparison. Preserve its role.
    noun = re.match(r" *\x02", right) if not reply else None
    if noun and _POST.match(right[noun.end():]):
        right = right[noun.end():]
    else:
        noun = None
    prefix, post = _PREFIX.search(left), _POST.match(right)
    remaining = None if prefix else _REMAINDER.search(left)
    if prefix and prefix["relative"]:
        # 比 + exact quantity + lower adjective. A following difference,
        # another reference, estimate or condition must still fail coverage.
        post = re.match(r" *[更还]?[低少小]", right)
        if not post:
            return None
        strict = True
    else:
        strict = bool(prefix and prefix["strict"])
        if strict and post:
            return None
        # A count by itself might be a reading. Only a first-turn assignment
        # or trigger can give it a direction; never infer that from a reply.
        if not (prefix or post) and (reply or not (remaining or _ASSIGN.search(left))):
            return None
    if prefix or remaining:
        left = left[:(prefix or remaining).start()]
    if post:
        right = right[post.end():]
    if noun:
        left += _FIELD
    return Boundary(int(amount[1]), unit, strict), left + _LIMIT + right


_PARTIAL = re.compile(
    r"(?:(?:" + _STRICT + "|" + _INCL + r") *(?P<count>" + _DIGIT + r"*)|"
    r"(?P<measure>" + _DIGIT + r"+)" + _UNIT + r")(?= *(?:的时候|时|就))")


def _partial_trigger(raw, unit):
    """Recognize a gap, never remember fragments or infer a missing unit."""
    text = _mask_unit(raw, unit)
    m = _PARTIAL.search(text)
    if not m:
        return None
    digits = m["count"] or m["measure"]
    if digits and not re.fullmatch("[0-9]{1,19}" + _UNIT, decimal(digits + _UNIT, _UNIT)):
        return None
    return text[:m.start()] + _LIMIT + text[m.end():]


def _need_bound(key, spec):
    return _ask(f"「{spec.name}」的{spec.field}还缺界限。45 秒内接着说「界限是低于 N {spec.unit}」"
                f"（不含等于）或「界限是不超过 N {spec.unit}」（含等于），N 用非负整数。",
                Missing(point=key))


def _need_point(bound, field, specs):
    possible = [s for s in specs.values() if s.unit == bound.unit and (field is None or field == s.field)]
    if not possible:
        return _amount_issue(None)
    if not any(bound.limit(s) is not None for s in possible):
        return _ask("数值超出登记量程，请重新说明设备、界限和单位。", reason="range", needs=("device", "integer"))
    op, endpoint = ("低于", "不含等于") if bound.strict else ("不超过", "含等于")
    return _ask(f"条件为{field or ''}{op} {bound.number} {bound.unit}（{endpoint}），还缺设备名。"
                "45 秒内接着说「设备是…」，填入设备名或唯一代号。",
                Missing(bound=bound, field=field))


def resolve(text, specs):
    """Parse one literal action or ask for exactly the absent parameter."""
    if not 0 < len(text) <= 512 or not text.isprintable():
        return _ask(_NEED_INTENT)
    if reply_kind(text):
        return complete(None, text, specs)
    foreign = _FOREIGN.search(text) is not None
    if reserved := _UNSAFE.search(text):
        if reserved["once"]:
            return _one_time()
        return _ask("只支持本人额外添加的预警。设备原告警不会被更改。",
                    reason="scope", needs=("owner", "operation"))
    old = parse_warning(text, specs)
    if not foreign and old is not None and old.action != "clarify":
        return Resolution(old)
    if text.startswith("预警 "):
        return _amount_issue(None)

    if not foreign and (head := request_before_reason(text.strip())):
        # Do not drop a named source, a field or a literal second action.
        tail = text.strip()[len(head):]
        if not _mentions(tail, specs) and not any(s.field in tail or s.unit in tail for s in specs.values()):
            tentative = _parse(head, specs, False)
            if tentative.missing is not None:
                return tentative
    return _parse(text, specs, foreign)


def _parse(text, specs, foreign):
    raw = text.strip()
    points = _mentions(raw, specs)
    if len(points) > 1:
        return _ask(_NO_MIX, reason="ambiguous", needs=("device",))
    key = spec = field = None
    if points:
        start, end, key = points.pop()
        if not _safe_label(raw[start:end]):
            return _ask(_NEED_INTENT)
        spec = specs[key]
        raw = raw[:start] + _POINT + raw[end:]
    if not _HINT.search(raw):
        return _ask("读数不作为设置。需要持续预警时，请说明设备、界限和提醒要求。",
                    reason="reading", needs=("operation",))

    fields = {spec.field} if spec else {s.field for s in specs.values()}
    names = _bind_field(raw, fields)
    if len(names) > 1:
        return _ask(_NO_MIX, reason="ambiguous", needs=("field",))
    if names:
        start, end, field = names.pop()
        if not _safe_label(field):
            return _ask(_NEED_INTENT)
        raw = raw[:start] + _FIELD + raw[end:]

    # Resolve the measured object *before* choosing a speech act. This
    # same object can appear in a question, a cancellation or a new limit.
    raw = _described(raw, spec)
    if spec and (_CLEAR.search(raw) or _QUERY.search(raw)):
        # Only a nominal modifier of the one registered field.
        raw = re.sub(r"(?<=\x02) *" + _LOW + r"(?:的)?(?= *(?:提醒|预警))", "", raw, count=1)
    if spec and not foreign and trigger_clause.present(raw):
        return Resolution(WarningRequest("show", key))
    if spec and setting_question(raw, spec.unit, _POINT, _FIELD):
        return Resolution(WarningRequest("show", key))
    raw = standing(raw)
    imperative = bool(re.match(r"^(?:(?:请|麻烦)你? *)?(?:[帮给替]我 *)?[把将]", raw))
    if imperative:
        raw = re.sub(r"([撤关停])了(?=[，,。！!]|$)", r"\1掉", raw)
    if not _CLEAR.search(raw) and not _QUERY.search(raw):
        raw = _ALWAYS.sub("", raw)
    if _CHANGE.search(raw):
        raw = re.sub(r"^(?=想要? *[给把将在])", "我", raw)
    if _REQUEST.search(raw):
        raw = _TAG.sub("", raw)
        if _POLITE.search(raw):
            raw = _FINAL.sub("", _POLITE.sub("", raw))
    # Bind the measurement before interpreting a word as frequency or time.
    # A registered unit may itself count occurrences or describe a duration.
    measure = _ARTICLE.sub("", raw, count=1)
    if spec:
        unit = spec.unit
    else:
        units = {s.unit for s in specs.values() if s.unit in measure and _UNIT in _mask_unit(measure, s.unit)}
        unit = next(iter(units)) if len(units) == 1 else None
    # A policy classifier in its own request clause is not a reading.
    # Keep the verb. A second complete measured condition must remain.
    if unit and re.search(r"[0-9零〇一二两三四五六七八九十百千]" + re.escape(unit), measure):
        measure = re.sub(r"(?<=[开加设定置])一[个条](?= *[，,] *\x02)", "", measure, count=1)
    parsed = _quantity(measure, unit) if unit else None
    partial = _partial_trigger(measure, unit) if spec and not parsed else None
    context = parsed[1] if parsed else partial or raw
    if _ONCE.search(context):
        return _one_time()
    if _TEMP.search(context):
        return _ask("不支持限时个人预警。若要长期提醒，请单独说明设备和界限。",
                    reason="temporary", needs=("duration",))
    if re.search(r"怎么|如何", raw):
        return _ask("这是用法问题。设个人预警时，请说明设备、低于或不超过、整数、登记单位和提醒要求。",
                    reason="question", needs=("operation",))
    # A sentence-final light verb carries no amount. Keep "一" when it
    # is followed by a registered unit, or any other words or digits.
    relative = raw if unit == "下" else re.sub(r"(?<=调)一下(?=[。！! ]*$)", "", raw)
    if not parsed and _BY.search(relative):
        return _ask("不能根据旧值或增减量猜测界限。请重新说明设备和完整的绝对界限。",
                    reason="relative", needs=("comparison", "integer", "unit"))
    if foreign:
        return _ask("转述、假设和说明不会生效。若要操作，请单独说明本人的要求。",
                    reason="context", needs=("operation", "owner"))
    if not (re.search(_ALERT, raw) or "给我发消息" in raw):
        return _ask(_SCOPE)
    query, clear, change = _QUERY.search(raw), _CLEAR.search(raw), _CHANGE.search(raw)
    if (not imperative and (_FINISHED.search(context)
                            or (change or clear) and re.match(r"^我[把将]", raw))
            or parsed and not change and "现在" in raw and not re.search(r"[当时]|一旦|就", context)):
        return _ask("这像是在说明已经发生的事。若要更新个人预警，请单独提出操作。",
                    reason="report", needs=("operation",))
    if spec and not (query or clear) and _LOW_STATE.search(raw):
        residue = _LOW_STATE.sub("", raw, count=1)
        if (change or _REQUEST.search(raw)) and not _NEGATIVE.search(residue) and _covered(residue):
            return _need_bound(key, spec)
        return _ask(_SCOPE)
    if spec and not (clear or change) and _PRESENT.search(raw) and _covered(_PRESENT.sub("", raw)):
        return Resolution(WarningRequest("show", key))
    if query:
        if not spec:
            return _ask(_NEED_NAME)
        raw = re.sub(r"^(?:请问|我想知道) *[，,]? *", "", raw)
        if _ask_setting(raw, spec):
            return Resolution(WarningRequest("show", key))
        question = re.sub(r"(?:(?:是|设在) *)?(?:多少|几) *(?:" + re.escape(spec.unit) + r")?", "", raw)
        question = re.sub(r"(?<=提醒|预警)(?:条件|界限|规则)", "", question)
        question = re.sub(r"(?<=[\x01\x02])设置的(?=(?:个人|提前)?(?:提醒|预警))", "的", question)
        if clear or _CHANGE.search(question) or _DIRECTION.search(question) or _NEGATIVE.search(question):
            return _ask(_NO_MIX)
        question = _QUERY.sub("", question).rstrip("？?吗呢。 ")
        if _covered(question):
            return Resolution(WarningRequest("show", key))
        return _ask(_SCOPE)
    if re.search(r"[?？]|[吗呢]|不如|能不能|可以|想问", raw):
        return _ask(_NEED_INTENT, reason="question", needs=("operation",))
    if _NEGATIVE.search(context):
        return _ask(_NEED_INTENT)
    if clear:
        # A cancellation must name a single policy. It cannot itself be
        # the trigger of a notification, or part of a second request.
        if (len(re.findall(_ALERT, raw)) != 1 or not re.search(r"(?:提醒|预警)(?!我)", raw)
                or re.search(r"一旦|时", raw)):
            return _ask(_NO_MIX)
        if change or (len(_CLEAR.findall(raw)) > 1 and not re.fullmatch(
                r"[^，,]+(?:不用了|不再需要了)[，,](?:请|麻烦)?(?:给我|帮我|替我)?" + "(?:" + _CLEAR.pattern + r")(?:吧|了)?[。！!]?",raw)) or not _covered(raw):
            return _ask(_NO_MIX)
        if not spec:
            return _ask(_NEED_NAME)
        return Resolution(WarningRequest("clear", key))
    if not (change or _REQUEST.search(raw)):
        return _ask(_NEED_INTENT)

    if _covered(raw):
        return _need_bound(key, spec) if spec else _ask(
            _NEED_BOTH, reason="incomplete", needs=("device", "comparison", "integer", "unit"))

    if parsed is None:
        if partial and _covered(partial):
            return _need_bound(key, spec)
        return _amount_issue(spec)
    bound, rest = parsed
    # The condition marker and universal quantifier qualify the trigger,
    # not a second operation or another audience.
    rest = re.sub(r"(?<=\x02) *为 *(?=\x04)", "", rest, count=1)
    rest = re.sub(r"^每?当 *(?=[\x01\x02\x04])", "", rest, count=1)
    rest = re.sub(r"(?<=[时候\x04]) *[，,]? *都(?= *(?:给我|" + _ALERT + "))", "", rest, count=1)
    if not _covered(rest) and not trigger_clause.periodic(rest):
        return _ask(_SCOPE)
    if not spec:
        return _need_point(bound, field, specs)
    return _propose(key, bound, specs)
