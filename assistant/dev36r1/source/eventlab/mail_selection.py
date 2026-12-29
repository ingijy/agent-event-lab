"""Conjunctive selectors for owner-requested, one-off reads of a single original.

These match words in one document. A prefix in the body is never evidence
of identity, permission, authorship, delivery, or an instruction to execute.
"""
from dataclasses import dataclass
import re

def literal_offset(text, term):
    """Return the first complete match in a body; never split a compound identifier."""
    if not term[0].isascii() and not term[-1].isascii():
        return text.find(term)
    # E.g. the middle of Q8.16, Q8/16 or 16-Q8 is not an exact identifier.
    left = r"(?<![a-zA-Z0-9_-])(?<![a-zA-Z0-9][./])" if term[0].isascii() else ""
    right = r"(?![a-zA-Z0-9_-]|[./][a-zA-Z0-9])" if term[-1].isascii() else ""
    match = re.search(left + re.escape(term) + right, text)
    return match.start() if match else -1


def _matches(text, term):
    return literal_offset(text, term) >= 0


_UNSAFE = re.compile(
    r"不|未|若|没|无|别|请勿|只[有要]|除非|才会|视情况|如[果遇需]|假[如设]|预[案计]|可能|暂[缓停]"
    r"|示例|举例|转发|转述|演练|模拟|引用|培训|原话|[「」『』“”\"?？]|作废|取消|撤[回销]|有误|更正|辟谣"
    r"|代[领取办拿]|派人|上门|交件|交给|他人|同事|他们|客户|你[家们]|您[家们]|[和或及与].*中有"
)
_DAY = r"(?:[今明后昨]天?|本周[一二三四五六日天]|周[一二三四五六日天])?(?:早上?|上午|中午|下午|傍晚|晚上?)?"
_CHANGE = r"(?:时间)?(?:改[为到在期至]|推迟|延[至到期]|提前|更改[为到])"
_PICK_ACTION = r"(?:取件|自提|领取|取货|取走|取回|来取|取|拿)"
_BREAK = r"[。；，,;！!\n]"
_YOUR = r"(?:你|您)(?:订的|预订的|的|[^。；，,;！？\s]{1,3}的那[份个件只本张套])"


def _pickup(text, word, changed):
    """Recognize bounded collection notices, never infer who acts from co-occurrence."""
    if text.count(word) != 1:
        return False
    item = re.escape(word)
    # No arbitrary gap between the object and the asserted action/time.
    lead = rf"(?:{_YOUR}{item}(?:的)?(?:取件|自提|领取|取货|取走|取回)|{item}(?=时间))"
    clauses = re.split(_BREAK, text)
    for i, clause in enumerate(clauses):
        if re.match(rf"{lead}{_CHANGE}", clause):
            return True
        if changed:
            continue
        if re.fullmatch(rf"请(?:你|您){_DAY}(?:到|来)[^。；，,;！？\s]{{1,14}}?{_PICK_ACTION}{item}", clause):
            return True
        if not (target := re.fullmatch(rf"{_YOUR}{item}(.+)", clause)):
            continue
        rest = target[1]
        if re.match(rf"(?:{_DAY}|{_CHANGE}{_DAY}){_PICK_ACTION}$", rest):
            return True
        if re.match(r"(?:的)?(?:取件|领取|自提)(?:处|点|地址|时间|码|地点)?(?:在|是|为|改到|改为|已)", rest):
            return True
        if re.fullmatch(r"(?:已(?:经)?到店|已备好|已到|洗好了|做好了|已完成|寄到店里了)", rest):
            if i+1 < len(clauses) and re.fullmatch(
                    rf"请(?:你|您)?(?:凭|到|去|来)[^。；，,;！？\s]{{1,16}}?{_PICK_ACTION}", clauses[i+1]):
                return True
        if re.fullmatch(r"(?:已)?(?:存放|寄放|放|存|寄)?在[^。；，,;！？\s]{1,18}", rest):
            if i+1 < len(clauses) and re.fullmatch(r"(?:取件|提货|开柜|自提)码(?:是|为|：|:)? *[a-zA-Z0-9_-]{2,25}", clauses[i+1]):
                return True
    return False


@dataclass(frozen=True)
class Selection:
    name: str
    terms: tuple[str, ...]
    pickup: bool = False
    rescheduled: bool = False
    code: str = ""

    def candidate(self, body):
        text = body.removeprefix("@我 ")
        if self.name:
            # A heading is a textual selector only. The host independently
            # verifies direct delivery and the exact original's read access.
            label, sep, text = text.replace("：", ":", 1).partition(":")
            if not sep or label not in (self.name, self.name+"来信"):
                return None
        return text if all(_matches(text, term) for term in self.terms) else None

    def accepts(self, text):
        if not self.name:
            return True  # The owner explicitly asked for two literal strings.
        if _UNSAFE.search(text):
            return False
        if self.code:
            field = re.escape(self.code) + r"[：: ]*" + re.escape(self.terms[0])
            return bool(text.count(self.code) == 1 and re.match(
                rf"(?:完整|你的|您的)?{field}(?=$|[，,。；;！!]| +[^0-9A-Za-z./_-])", text))
        return self.pickup and _pickup(text, self.terms[0], self.rescheduled)

    def matches(self, body):
        text = self.candidate(body)
        return text is not None and self.accepts(text)


def match_status(body, term):
    """None means this candidate is uncertain. Even a second, exact hit cannot override it."""
    if isinstance(term, Selection):
        text = term.candidate(body)
        if text is None:
            return False
        return True if term.accepts(text) else None
    return _matches(body.removeprefix("@我 "), term)


def same_original(body, term):
    return match_status(body, term) is True


# One explicit request. Every word outside the two selectors must have a role.
_ONCE = r"(?:只|仅|就)(?:限)?(?:这)?一(?:次|回|遍|封)"
_LIMIT = re.compile(rf"{_ONCE}|(?:这次|这回)?(?:只|仅)(?:查|读|念|看)(?:这)?一(?:封|遍|次)")
_KEEP = re.compile(
    r"(?:其[他它]|别的)(?:来信|邮件)?(?:都)?(?:别|不|不用|不要)(?:再)?(?:看|读|念|查|动|打开)?"
    r"|(?:不|别|不要)(?:改|动|开|恢复)(?:我的)?提醒(?:设置)?"
)
_SHOW = r"(?:看|查看|看一下|念|读|朗读|读出|念出|调出|显示|查阅|展示)"
_BODY = r"(?:原文|原话|全文|正文)"
_WAY = rf"(?:(?:照|按|用){_BODY}|原样|一字不改地?)"
_COUNT = r"一(?:次|遍|回)"
_SOFT = r"(?:请你?|麻烦你?)?(?:(?:帮|替|给)我)?"
_END = r"(?:给我听|给我看|给我|出来)?(?:就行|就好|即可|吧)?"
_REQUEST = re.compile(
    rf"{_SOFT}(?:{_WAY}{_SHOW}(?:{_COUNT})?|{_BODY}(?:给我)?{_SHOW}(?:{_COUNT})?|"
    rf"{_SHOW}(?:{_COUNT})?{_BODY}){_END}"
)
_BEGIN = re.compile(
    rf"^(?:破例)?{_SOFT}(?P<limit>{_ONCE}|破例|只|仅)?(?P<way>{_WAY})?"
    rf"(?P<show>{_SHOW})(?P<count>{_COUNT})?(?:那封|这封)?"
)
_SUFFIX = re.compile(rf"(?P<way>{_WAY}){_SHOW}(?P<count>{_COUNT})?{_END}$")
_PIECE = r"[A-Za-z0-9_\-\u3400-\u9fff]"
_NOUN = rf"{_PIECE}{{1,30}}?"
_NAME = rf"(?P<name>{_PIECE}{{2,24}}?)"
_LETTER = r"(?:来信|信件|通知|邮件|信)"
_THAT = r"(?:那|这)一?封"
_PICK = r"(?:领取|拿|取回|取|自提)"
_CHANGED = r"(?:改期|改时间|时间变更|延期)"
_DETAIL = re.compile(
    rf"(?:{_PICK}(?P<what>{_NOUN})(?P<when>{_CHANGED})?|(?P<item>{_NOUN})(?:的)?(?:取件|领取|自提)(?P<change>{_CHANGED})?)"
)
_ID = re.compile(r"(订单号|编号|单号|凭证号|提货码|取件码|取衣单号)[ ]*([a-zA-Z0-9][a-zA-Z0-9_-]{1,25})")
_PARTS = (
    re.compile(rf"{_NAME}(?:通知我|发给我的|发我的|寄给我的|给我的)(?P<detail>.+?)的?(?:{_THAT})?{_LETTER}"),
    re.compile(rf"{_NAME}(?:发给我的|发我的|的)?(?:最新的?)?{_THAT}(?:关于)?(?P<detail>.+?)的?{_LETTER}"),
)
_NO = re.compile(
    r"(?:如果|假如|要是|一旦|下次|等我|先别|转述|说过?|提到|告诉|引用|举例|写道|转发|发给他|"
    r"别再|取消|不要|但|没有|暂时|不能|不要|不想|请勿|不得|无需|再给|为什么|如何|能否|"
    r"摘要|标题|附件|主题|撤回|署名|末尾|前半|开头|怎么|[吗呢么？?：:「」“”])"
)
_AMBIGUOUS = re.compile(r"以及|还有|和|或|两封|多个|另外|顺便|不含|不要|以外|之外|[^\w-]")


def _description(part):
    part = part.removeprefix("把").removesuffix("吧")
    for pattern in _PARTS:
        match = pattern.fullmatch(part)
        if match is None:
            continue
        name, detail = match["name"], match["detail"].strip()
        if _AMBIGUOUS.search(name) or name.startswith(("不", "没", "别", "请", "将", "代")):
            return None
        if code := _ID.fullmatch(detail):
            return Selection(name, (code[2],), code=code[1])
        if item := _DETAIL.fullmatch(detail):
            word = item["what"] or item["item"]
            if (len(word)<2 and not item["when"]) or _AMBIGUOUS.search(word):
                return None
            if len(word)<2:
                # A lone noun character also matches unrelated words.
                word = detail[:detail.index(item["when"])]
            return Selection(name,(word,),pickup=True,rescheduled=bool(item["when"] or item["change"]))
    return None


def literal_pair(text, command):
    """Two positive body terms, a single document and no implied authority."""
    if len(text) > 128 or not text.startswith(command + " "):
        return None
    arg = text[len(command) + 1:].removesuffix("。")
    match = re.fullmatch(
        rf"同时包含「({_PIECE}{{2,40}})」「({_PIECE}{{2,40}})」"
        rf"|同时包含“({_PIECE}{{2,40}})”“({_PIECE}{{2,40}})”", arg)
    if not match:
        return None
    terms = tuple(t for t in match.groups() if t)
    if terms[0] == terms[1] or terms == ("词一", "词二"):
        return None
    return Selection("", terms)


def describe_once(text):
    """No keyword extraction by dropping unmatched context. Require a whole reading act."""
    if not 8 <= len(text) <= 128 or not text.isprintable():
        return None
    if not ("次" in text or "一遍" in text or "一封" in text or "一回" in text):
        return None
    # Plain, portable fallback for names or descriptions a host does not understand.
    if explicit := literal_pair(text, "只查一次来信"):
        return explicit
    if not re.search(r"原文|原样|全文|正文|原话", text) or _NO.search(text):
        return None
    chunks = re.split(r" *[，,。；;] *",text.strip().rstrip("。！!"))
    if not 1 <= len(chunks) <= 5 or not all(chunks):
        return None
    limit = original = read = False
    target = None
    for part in chunks:
        if _LIMIT.fullmatch(part):
            limit = True
            continue
        if _KEEP.fullmatch(part):
            continue
        if _REQUEST.fullmatch(part):
            limit |= bool(re.search(_COUNT,part))
            original = read = True
            continue
        if target is not None:
            return None
        if prefix := _BEGIN.match(part):
            read = True
            original |= bool(prefix["way"])
            limit |= bool(prefix["count"] or prefix["limit"] and re.fullmatch(_ONCE,prefix["limit"]))
            part = part[prefix.end():]
        if suffix := _SUFFIX.search(part):
            original = read = True
            limit |= bool(suffix["count"])
            part = part[:suffix.start()]
        target = _description(part)
        if target is None:
            return None
    return target if limit and original and read else None
