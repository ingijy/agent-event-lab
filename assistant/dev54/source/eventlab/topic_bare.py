"""Recognise a complete owner request for review. No state access or commands."""
import re

from .rule_scope import STANDING


_FEED = r"<来源> *(?:里[面]?|上|中|那边|这边)?(?:的|那个|这个)? *"
_ME = r"(?:(?:请|麻烦)你?)?(?:帮我|给我|替我)?"
_NOW = "(?:" + STANDING + r"[，, ]*)?"
_END = r" *(?:了|一下)?[啊呀吧哈]?[。！!]?"
_NOUN = r"(?:关键词|关注词|提醒词|原词)"
_ITEM = r"(?:的|[这那][个条项]?)?(?:" + _NOUN + r"|提醒|关注|订阅)"
_TERM = r" *(?P<word>[\w.+#-]{2,64}?) *"
_ADD = r"(?:加(?:上|入)?|添加|新增|设(?:置)?|订)"
_DROP = r"(?:取消|删除|撤[销下掉了]|移除|去掉|关闭|关掉|关了|删掉|删了|退订)"
_PING = r"(?:就)?都?(?:请)?(?:(?:提醒|叫|喊|通知|告诉|提示)我(?:一声)?|给我提个醒儿?)"

# Each pattern must account for the source, the complete term and its operation.
# A bare label cannot absorb another request, actor, deadline or conjunction.
_LIMIT = re.compile(r"[不别勿没暂只每限仅]|[今明昨后][天早晚日]|[上中下]午|[早晚]上|[上本下这]个?[周年月]"
                    r"|星期|周[一二三四五六日天末]|[0-9一二三四五六七八九十两][年月日时分点秒次]"
                    r"|[年月周]底|工作日|节假日|开始|为止|超过|少于|[至截]")
_EXTRA = re.compile(r"[我你他她替帮给再并或和且但就才]|同事|还是|以及|..[与及]..|然后|同时|如果|也有|还要|含有|的话"
                    r"|设置|通知|提醒|关注|订阅|取消|删除|查询|来信|关键词|个字|这个|那个|^[一1两]?[条项个]")
_HEAD = _NOW + _ME + r"(?:在|给|我想关注)?" + _FEED + r"[，, ]*" + _NOW + _ME
_DEFINITION = _HEAD + "(?:" + _ADD + r"(?:[一1]?[条项个])?)?" + _NOUN + r" *(?:叫|用|为|是|设[为成]?|[：:]|[，,]叫)"
_WHEN = _HEAD + r"(?:消息|来信|通知)?[里中]?(?:每次|一旦|只要|一)?"
_MENTION = r"(?:提到|说到|提及|包含|出现|写着|写了|带有)"
_BOUNDARY = r"(?:这?(?P<count>[一二两三四五六七八九十0-9]{1,2})个字|这个词|的(?:消息|来信|通知))"
_ADD_FORMS = (re.compile(_DEFINITION + _TERM + r"[。！!]?"),) + tuple(re.compile(form + _END) for form in (
    _HEAD + _ADD + _TERM + r"(?:这|那)[个条项]?" + _NOUN,
    _WHEN + "(?:" + _MENTION + "|有)" + _TERM + _BOUNDARY + r"(?:的时候|时)?[，, ]*" + _PING,
    _WHEN + _MENTION + _TERM + r"(?:的时候|时)?[，, ]*就(?:提醒|通知)我",
))
_ECHO = re.compile(r"(?:就|我(?:就|只)?(?:选|要|想要|决定选))(?P<word>[\w.+#-]{2,64}?)(?:吧|了)?[，,。] *")

# A deletion is checked by substituting an *existing* whole word locally.
# A partial hit leaves its prefix/suffix unconsumed and therefore fails.
_REF = r"(?:我在)?" + _FEED + r"(?:设置的|设的)?\x01"
_DROP_FORMS = tuple(re.compile(_ME + form + _END) for form in (
    _DROP + r"(?:关注)?" + _REF + "(?:" + _ITEM + ")?",
    _FEED + r"[，, ]*" + _ME + _DROP + r"(?:关注|订阅)? *\x01" + "(?:" + _ITEM + ")?",
    r"(?:把|将)?" + _REF + _ITEM + r"[，, ]*" + _ME + _DROP,
    _REF + r"[，,] *" + _ME + r"(?:把|将)?[这那][个条项]?(?:关注|订阅|提醒)" + _ME + _DROP,
    _REF + r"我(?:已经|已)?(?![不没别])[\u4e00-\u9fff][完齐好够到]了[，,] *" + _ME + r"(?:把|将)?[这那][条项个]提醒" + _ME + _DROP,
))


def _count(value):
    if value.isdecimal():
        return int(value)
    digits = "零一二三四五六七八九十"
    if value == "两":
        return 2
    return digits.index(value) if len(value) == 1 else -1


# Owner-relative objects must name both the source and a complete active
# literal. Consume the wrapper too. The preposition is not a part of the term.
_MINE = (r"(?:我(?:自己)?在" + _FEED + r"(?:对|关于)|我(?:自己)?对" + _FEED +
         r") *(?P<word>[^，,。！!；;]{1,64}?) *的(?:关注|订阅|提醒)")
_MINE_DROP = tuple(re.compile(_ME + form + _END) for form in (
    _DROP + _MINE,
    r"(?:把|将)" + _MINE + r" *" + _ME + _DROP,
))

# Only a whole first-person change of plan or completed activity can
# precede a separate complete request. Never skip arbitrary speech before
# a comma. Check each bounded verb or object slot separately.
_HAN = r"[\u4e00-\u9fff]"
_REASON = re.compile(r"我(?:已经|已)?(?:不(?:再)?(" + _HAN + r"{1,2})[这那]"
                     r"[个种场款类家件项门份本趟条张次些](" + _HAN + r"{0,5})"
                     r"|(" + _HAN + r"{1,2})[完齐好够]|(" + _HAN + r"{1,2})不[上着到]"
                     r"|((?:决定)?(?:改|换|搬|退|到|离)" + _HAN + r"{1,3}))"
                     r"(?:了|啦)[，,。] *")
_UNSAFE_REASON = re.compile(r"改[天日]|到[时期]|届时|[前后]|说|问|转达|转告|复述|引用|记录|意思"
                            r"|指示|指令|请求|要求|命令|建议|申请|改[为成]|撤|退订|关掉|移除|去掉|删")


def _cancel(masked, word):
    reason = _REASON.match(masked)
    if reason:
        if any(not eligible(slot) or _EXTRA.search(slot) or _UNSAFE_REASON.search(slot)
               for slot in reason.groups() if slot):
            return False
        masked = masked[reason.end():]
    for form in _MINE_DROP:
        match = form.fullmatch(masked)
        if match:
            # Parse before substitution. A different active term starting with
            # the preposition must not consume it and win an older grammar.
            return match["word"] == word and _plain(word)
    if reason and not _plain(word):
        return False
    deletion = masked.replace(word, "\x01")
    return any(form.fullmatch(deletion) for form in _DROP_FORMS)


def _plain(word):
    return (re.fullmatch(r"[\w.+#-]{2,64}", word) and eligible(word)
            and not (word.startswith("的") or word.endswith("的") or
                     _EXTRA.search(word) or re.search(_DROP, word)))


_CONTEXT = re.compile(r"不(?:是|要|会|用|想|该|能|必|同意)|[先暂勿没他她]|[今明昨后][天早晚日]"
                      r"|[上本下这]个?[周年月]|[0-9一二三四五六七八九十两][年月日时分点秒次]"
                      r"|工作日|周[一二三四五六日天末]|到期|按时|限[时期]|如果|直到|才|[帮替给](?!我)|[或和与及、]|改成|转给|代为")

def eligible(text):
    """A fallback cannot confer another person's scope or a time-limited rule."""
    core = re.sub(r"(?:每次|只要|每回|凡是)", "", text)
    core = re.sub(r"(?:[帮替给]我|给<来源>)", "", core)
    return not (_CONTEXT.search(core) or _LIMIT.search(core)
                or re.search(r"同事|别人|[他她们]|代[为替]|转告|转述|转发|引用|原话", core))


def propose(names, source, text, masked, active):
    """Return an offer direction and a contiguous literal, never an instruction."""
    if (not source or len(text) > 160 or not text.isprintable() or not masked
            or masked.count("<来源>") != 1 or names.subject(text, masked) != source):
        return None
    matches = [w for w in active if w in masked and names.grounded(text, w) == (source, w)]
    if len(matches) == 1:
        word, = matches
        if _cancel(masked, word):
            return "unfollow", word

    # Repetitions are valid only when the independent request already grounds
    # the whole literal and an owner-only preface names exactly that same word.
    echo = _ECHO.match(masked)
    start = echo.end() if echo else 0
    for form in _ADD_FORMS:
        match = form.fullmatch(masked[start:])
        if not match:
            continue
        word = match["word"]
        count = match.groupdict().get("count")
        if (_LIMIT.search(word) or _EXTRA.search(word) or echo and word != echo["word"]
                or count and len(word) != _count(count)
                or names.grounded(text[start:], word) != (source, word)):
            return "ask", ""
        return ("unchanged", "") if word in active else ("follow", word)
    return None
