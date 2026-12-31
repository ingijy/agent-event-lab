"""Scope around an owner's rule. No model calls or permission decisions."""
import re


# A standing instruction begins now, or states that it also applies in
# future. Future intervals, frequencies and end dates remain unconsumed.
STANDING = r"(?:(?:从|自)(?:现在|今天|此)(?:开始|起|往后)|[今以往日]后)"
_STANDING = re.compile(r"(?:^|(?<=[，,\x01])) *" + STANDING)
_THANKS = re.compile(r"[,，] *(?:谢谢|多谢|感谢)(?:你|您)?[了啦]?[!！。]? *$")
# Politeness is discardable only as an entire trailing clause.
_ALL = re.compile(r"(?<=[时候])都(?= *(?:给我|提|通知|喊|叫|告诉|发))")


def standing(text):
    """Remove one unbounded time qualifier and no other condition.

    Call on text whose source labels have already been replaced. A
    dangling temporal prefix can qualify the whole following clause.
    """
    text = _THANKS.sub("", text)
    text = _STANDING.sub("", text, count=1)
    return _ALL.sub("", text, count=1)


# An owner can refer to how they made a setting when asking what it *is*.
# Questions about history, the latest reading, another person or a new
# value require separate answers. Prove the entire interrogative instead
# of dropping "之前" or granting all questions containing a device name.
_WHEN = r"(?:上回|上次|之前|以前|当时|当初)?"
_MINE = r"我" + _WHEN + r"(?:自己)?"
_CONFIG = r"(?:设(?:置)?|定|订|加|留)的"
_POLICY = r"(?:个人|提前)?(?:提醒|预警|通知)(?:线|阈值|条件|规则)?"
_ASK = r"(?:(?:请|麻烦)?(?:帮我|给我|替我)?(?:查|看)(?:询|看|查|一下)?[,， ]*)?"
_STOP = r"(?:来着|吗|呢|呀|啊)?[。？?]?"
_WHAT = r"(?:是|在|为)?(?:什么|多少|几)"
_INDIRECT = r"(?:叫|喊|通知|提醒|提示|告诉)我"


def setting_question(text, unit, point, field):
    """Match a single, current personal policy as the interrogative object.

    Called with one unique point and catalogue quantities already bound.
    Returning True permits only the standard gated 'show' operation.
    """
    if len(text) > 140 or text.count(point) != 1:
        return False
    text = text.replace(" ", "")
    if not re.search(r"多少|几|什么", text):
        return False
    target = re.escape(point) + "的?" + re.escape(field) + "?"
    bound = r"(?:低于|不超过|少于|还?剩下?|降到)?(?:几|多少)" + re.escape(unit)
    value = bound + r"(?:的时候|时)?(?:就|会)?" + _INDIRECT
    forms = (
        _MINE + r"(?:给|在)?" + target + _CONFIG + "是?" + value,
        target + _POLICY + "[，,]?" + _MINE + "让你" + value,
        target + _MINE + _CONFIG + _POLICY + _WHAT,
        target + _POLICY + "[，,]?" + _MINE + _CONFIG + "(?:数值?|界限|条件|规则)?" + _WHAT,
    )
    return any(re.fullmatch(_ASK + form + _STOP, text) for form in forms)

# A trailing purpose can explain a request, never authorize it. The only
# result allowed from this split is a specific follow-up question. A
# qualified request, second predicate or new quantity remains unresolved.
_REASON = re.compile(r"(.{1,240})[,，] *(?:以免|免得|省得|避免)([一-龥]{2,32})[。！!]?$")
_RESTRICTED = re.compile(
    r"[请你您他她它们别勿限仅只每再并或]|提[醒示]|通知|告[知警]|预警|发给|取消|改[成为到]|"
    r"不用|不[许要必可]|例外|否则|但[是凡]?|除[了非]|条件|同时|之[前后]|期间|"
    r"[今明昨后前当本下上这][次天回周月晚早午班]|[日天周月年晚早班时分秒刻点]|"
    r"[零〇二两三四五六七八九十百千]|一(?!半)"
)


def request_before_reason(text):
    match = _REASON.fullmatch(text)
    if match and not _RESTRICTED.search(match[2]):
        return match[1]
    return None
