"""Explicit, one-turn requests for one local original.

The caller must still authenticate the owner, opt in, establish a unique
current direct delivery and recheck it at publication. No topic dictionary.
"""
import re

from .lookup import search_request
from .mail_selection import describe_once

ONCE_TEXT = "只查一次来信"

# The short form reserves a single noun-like argument. Reject obvious
# speech acts (confirmation, additional actions, reference to another
# speaker or expired instructions) instead of looking them up literally.
# A conservative refusal costs a second, more specific request.
_ACTION = r"(?:请|帮|发|转|给|查|看|读|打开|改|删|取|关|推|开|停|恢复|授权|同意|需要)"
_META = re.compile(
    r"什么|为何|为什么|有啥|如何|怎么|怎样|是不是|是否|有何|谁说|能否|要不要|(?:能|可以|会).*(?:呢|啊|吗|么|设置|提醒|权限)"
    r"|(?:了|的|吧|呀|啊|呢|吗|嘛|么|没|行不行|好不好|可以不|才行)$"
    r"|^(?:不[用必]|无需|请问|取消|算了|这是|那是|我说|你说|如果|谁|能不能|能否|会不会|帮我|别|不要|并|顺便)"
    r"|(?:说|讲|写|转述|提到)的|失效|撤权|过期|[一二两三四五六七八九十数几多0-9]封"
    rf"|(?:先|再|另|也|都|并|接着|顺便|又|给我|请你?|能|不|勿|没|未|要求){_ACTION}"
    r"|[吗么呢]$|(?:操作|使用)(?:指引|指南|说明|步骤)|(?:开|关|打开|关掉|恢复|暂停|关闭|开启)(?:一?下)?(?:所有|全部)?提醒"
    r"|(?:不要|别再?|不想|不必|不用)(?:查|看|读|发|给)|再(?:查|读|看|把|开)|[两多几]封|的用法$"
    r"|难道|难不成|莫非|何必|谁让|哪能|(?:^.{2,}|[他她您])说(?!明)(?=.)|转述|[让叫][我你他她]|告诉我"
    r"|转发|发给|转给|抄送|删除|撤回|撤销|^(?:停一?下|暂停|算啦|不是|可以)"
    r"|先别|等我|再说$|啥意思|(?:只|仅|仅仅)(?:限|要|看|查|读|给|念|显示|用|查看)?(?:个)?(?:标题|题目|摘要|开头|署名|日期|主题|发件人)"
    r"|禁止|不准|不许|勿读|严禁|不可|拒绝|^(?:仅限|等到?|待确认|暂不|晚点|以后再)|(?:先|再|稍后)(?:念|展示|确认|显示|打开|查看)"
    r"|^[我你他她您]们?(?:想|要|需|得|能|可|让|叫|没|不|并|真)"
)
_JOINT = re.compile(r".{2,}(?:和|及|还有|以及|或者|跟|并且|还有那封).{2,}")
# An unquoted shortcut cannot express field selection, a prohibition or a
# condition. Reserve the whole class for a clarification even if the source
# literally contains these words. A quoted, explicit full-body read is separate.
_QUALIFIER = re.compile(
    r"正文|原文|全文|标题|主题|题目|摘要|概要|简介|署名|发件人|收件人|日期|开头|结尾|附件"
    r"|不[要准可得含想许用看读取显示]|(?:切|请|千万)?勿|禁止|别再?|暂[缓不]|"
    r"稍等|先等|待我|等我|先确认|再决定|再问|就行|即可|就好|不用了|算了|"
    r"(?:(?:等|待).*(?:批准|确认|同意)|若|倘|假[如使]|除非|一旦)"
    r"|(?:再|才|然后|随后|之后|后|时)(?:能|可以|允许|需要|要)?(?:读|念|查|看|打开|展示|给我)"
)
_QUOTED = re.compile(r'“([^“”]+)”|「([^「」]+)」|"([^"]+)"')
_BOUNDARY = r"(?:[，,。！!]+| +)"
_READ = r"(?:查(?:看|阅)?|看(?:看)?|读|调出|给我看(?:看)?|给我读|找(?:出)?)"
_HELP = r"(?:(?:请你?|麻烦你?)?(?:帮我|替我|给我)?)"
_LETTER = r"(?:来信|邮件|私信|信件)"
_ONCE = rf"(?:只|就)(?:{_READ})?这?一次"
_LITERAL = r"(?:写着|含有?|包含|提到|带有?|写有)"
_MATCH = rf"(?:{_LITERAL}|关于)"
_ORIGINAL = r"(?:原文|正文|原话|全文)"
_KEEP = re.compile(
    r"(?:(?:别|不要)(?:再)?(?:改|动|打开|恢复|开)(?:我的)?提醒(?:设置)?"
    r"|(?:我的)?提醒(?:设置)?(?:继续关着|别动|别改|保持(?:不变|暂停|关闭)|照旧|不用改|不要开))"
)


def _keyword(value, *, literal=False):
    if not value or value in ("关键词", "关键字"):
        return None
    # Only a complete sentence with an explicit quoted literal can turn
    # words such as "不用了" into a search term. Never relax the shortcut.
    if not literal and (_META.search(value) or _JOINT.fullmatch(value) or _QUALIFIER.search(value)):
        return None
    if not 2 <= len(value) <= 40 or any(s.isspace() for s in value):
        return None
    parsed = search_request("查来信 " + value)
    return value if parsed and parsed.term == value else None


def _classify(text):
    """Replace exactly one delimited topic, then account for every clause."""
    if not re.search(r"(?:只|就).{0,8}一次", text):
        return None
    if not re.search(_LETTER, text) or not re.search(_ORIGINAL, text):
        return None
    spans = list(_QUOTED.finditer(text))
    if len(spans) == 1:
        match = spans[0]
        term = next(t for t in match.groups() if t is not None)
    elif not spans:
        # Validate size AFTER extracting the topic. A minimum here would
        # backtrack from 含有猫 to 含 + 有猫, silently changing the target.
        match = re.search(rf"{_READ}(?:这?一次|一下)?({_MATCH})?([a-zA-Z0-9\u3400-\u9fff]{{0,16}}?)"
                          rf"(?=的?那一?封{_LETTER})", text)
        if not match:
            return None
        term = match[2]
        if re.search(rf"^(?:{_READ})?一下|不|别|没|勿|要|如果|原文|先|改成|取消|暂停|拒绝|一次", term):
            return None
    else:
        return None
    literal = bool(spans and re.search(_LITERAL + "$", text[:match.start()]))
    if not _keyword(term, literal=literal) or (not spans and len(term) > 8):
        return None
    i, j = match.span(2) if not spans else match.span()
    masked = text[:i] + "\0" + text[j:]
    parts = re.split(_BOUNDARY, masked.rstrip("。！!"))
    if not 1 <= len(parts) <= 5:
        return None
    # A leading self-reminder must name exactly the same topic as the request.
    if len(parts) > 1 and parts[0] in (term+"我得核一下", term+"我想核对一下", term+"我得确认一下"):
        parts = parts[1:]
    limited = request = asks_original = invitation_seen = False
    for part in parts:
        if _KEEP.fullmatch(part):
            continue
        if re.fullmatch(_ONCE, part):
            limited = True
            continue
        if re.fullmatch(rf"(?:我(?:只)?想|给我|我需要)(?:看|读){_ORIGINAL}", part):
            asks_original = True
            continue
        if request:
            return None
        # A light verb suffix is not an authorization count. Never strip
        # a bare 下 from an unquoted topic such as 下周预算.
        soft = r"一下|下" if spans else r"一下"
        prefix = (rf"(?:我想|我要|我需要|{_HELP})(?P<limit>只|就)?{_HELP}"
                  rf"{_READ}(?:(?P<count>这?一次)|{soft})?")
        obj = rf"(?:{_MATCH})?\x00的?(?:那一?封|这一?封)?{_LETTER}"
        normal = re.fullmatch(prefix + obj + rf"(?P<original>的?{_ORIGINAL})?(?:吧)?", part)
        if normal and not invitation_seen:
            request = True
            limited |= bool(normal["limit"] and normal["count"])
            asks_original |= bool(normal["original"])
            continue
        # A separated topic is allowed only after a complete one-time
        # instruction for the letter, with no other implied action.
        invitation = re.fullmatch(rf"(?:只|就){_HELP}{_READ}这?一次{_LETTER}", part)
        if invitation and not invitation_seen:
            invitation_seen = limited = True
            continue
        if invitation_seen and re.fullmatch(rf"把\x00的?{_ORIGINAL}(?:给我|给我看|读给我听)", part):
            request = asks_original = True
            continue
        return None
    return term if limited and request and asks_original else None


_LIMIT = re.compile(
    rf"(?:我)?(?:只|仅|就)(?:想|要)?{_HELP}(?:{_READ})?(?:这一次|这次|本次|一次)"
)
_NOT_SUBSCRIBING = re.compile(
    r"(?:别|不要|不用)(?:再)?(?:给我|帮我)?(?:订阅|开(?:启)?(?:后续|以后|消息|来信)?(?:提醒|通知))"
)
_ONE_ITEM = rf"(?:{_MATCH})?\x00的?(?:那|这)?一?(?:封(?:信|消息|{_LETTER})|条(?:消息|私信)|{_LETTER})"
_REQUEST = re.compile(
    rf"(?:我(?:想|要)|{_HELP}){_READ}(?:一下|下)?{_ONE_ITEM}(?P<body>的?{_ORIGINAL})?吧?"
)
_READ_OUT = re.compile(
    rf"{_HELP}(?:把|将)?{_ONE_ITEM}的?(?:按|照着|照)?{_ORIGINAL}"
    r"(?:(?:念|读|展示|显示)(?:出来|给我听?|一下|一遍)|给我(?:看|听)?)(?:就行|即可|吧)?"
)


def _quoted_request(text):
    """Allow one quoted selector across clauses, with no residual actions.

    An unqualified question about ability is not a grant. A polite request
    ending in 吗 needs a separate imperative limiting it to one read.
    """
    matches = list(_QUOTED.finditer(text))
    if len(matches) != 1:
        return None
    span = matches[0]
    term = next(value for value in span.groups() if value)
    if not _keyword(term, literal=bool(re.search(_LITERAL + "$", text[:span.start()]))):
        return None
    masked = text[:span.start()] + "\0" + text[span.end():]
    clauses = re.split(r" *[，,。；;！!] *|(?<=[?？]) *(?=\S)", masked.rstrip("。！!"))
    if not 1 <= len(clauses) <= 5 or not all(clauses):
        return None
    limited = request = body = polite = imperative = False
    for clause in clauses:
        if _KEEP.fullmatch(clause) or _NOT_SUBSCRIBING.fullmatch(clause):
            continue
        if re.fullmatch(r"(?:这一次|只这一次|就这一次)(?:就好|就行|即可)", clause):
            if limited:
                return None
            limited = True
            continue
        if limit := _LIMIT.match(clause):
            if limited:
                return None
            limited = True
            prefix = limit.group()
            clause = clause[limit.end():]
            imperative = bool(re.search(_READ, prefix))
            if not clause:
                continue
            if imperative:
                clause = "查" + clause
        if re.fullmatch(rf"(?:给我|我(?:要|想看|要看)|看|读){_ORIGINAL}(?:就行|即可|吧)?", clause):
            body = True
            continue
        if request:
            return None
        if question := re.fullmatch(r"(?:能|可以)(.+)吗[？?]", clause):
            polite = True
            clause = question[1]
        if found := _REQUEST.fullmatch(clause):
            body |= bool(found["body"])
        elif _READ_OUT.fullmatch(clause):
            body = True
        else:
            return None
        request = True
    return term if limited and request and body and (not polite or imperative) else None


def unclear_read(text):
    """A local clarification carries no permission, and never consults the inbox."""
    if not re.search(r"来信|邮件|私信|信件|那封|这封|封信|取件信|信箱|邮箱", text):
        return False
    if re.search(r"翻译|译成|写信|起草|草拟|改写|润色|造句|写一封|拟一封|写个|写个?标题|文案", text):
        return False
    if re.search(r"转发|转寄|字数|有几段|只报|只说|上一封|上次|刚.{0,4}(?:查|打开|看|读)", text):
        return False
    # A quoted reference plus a read verb does not establish a selector.
    # Ask for a fresh complete request, not permission to reuse this text.
    if (_QUOTED.search(text) and re.search(r"(?:那|这|其中一)封", text)
            and re.search(r"原文|正文|全文|念|读|听|查看", text)):
        return True
    # Unfulfilled read request, not a comment on a past delivery.
    return bool(re.search(r"一[次遍回].{0,48}(?:原文|正文|全文|原样|原话|标题)"
                          r"|(?:原文|正文|全文|原样|原话|标题).{0,32}一[次遍回]"
                          r"|(?:请|帮我|替我|我想|给我)(?:再|先)?(?:看|读|查|打开|念|展示)", text))


def once_term(text):
    if not isinstance(text, str) or len(text) > 128 or not text.isprintable():
        return None
    if selection := describe_once(text):
        return selection
    if text.startswith(ONCE_TEXT + " "):
        return _keyword(text[len(ONCE_TEXT)+1:].removesuffix("。"))
    if "次" not in text:
        return None
    if "?" not in text and "？" not in text and "一次" in text:
        if found := _classify(text):
            return found
    return _quoted_request(text)
