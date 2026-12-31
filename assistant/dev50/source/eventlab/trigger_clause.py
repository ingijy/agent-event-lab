"""A closed, positive grammar over grounded roles. It has no authority to write.

A point and field have to be exact catalogue spans. A limit is a single
validated integer comparison. Literals that remain outside a role must all
belong to the same conditional request; free prose never disappears here.
"""
import re

# The input contract rejects control characters before catalogue masking.
# Grouping by roles keeps new device names, units and subject matter out.
POINT, FIELD, LIMIT = "\x01", "\x02", "\x04"
_MEASURE = FIELD + r"(?:数量|余量)?"
_SUBJECT = rf"(?:{POINT}(?:的?{_MEASURE})?|{_MEASURE})"
_EACH = r"(?:每次|每当|只要|当|一旦)"
_TRIGGER = rf"(?:{_EACH}{_SUBJECT}|{_SUBJECT}(?:以后)?{_EACH}?|{POINT}{_EACH}{_MEASURE})"
_WHEN = r"(?:(?:的)?时候|时)?"
_REQUEST = r"(?:(?:请|麻烦)你?)?(?:帮我|替我|给我)?"
_ALERT = r"(?:提醒我|通知我|告诉我|叫我|提示我|喊我|给我发消息)"
_JOIN = r"(?:就|才|都)?"
_SEP = r"[，,]?"
_COMPOSE = re.compile(
    rf"(?:以后)?{_TRIGGER}{LIMIT}{_WHEN}{_SEP}{_JOIN}{_REQUEST}{_ALERT}"
    rf"|{_REQUEST}(?:以后)?{_TRIGGER}{LIMIT}{_WHEN}{_SEP}{_JOIN}{_ALERT}")
_RULE = r"(?:个人|提前)?(?:提醒|预警)"
_STATUS = re.compile(
    rf"{_REQUEST}(?:查|看)(?:询|查|看|一下)?{POINT}的?(?:{_MEASURE}的?)?{_RULE}(?:现在)?(?:有没有|还)(?:开着?|生效|启用)"
    rf"|{POINT}的?(?:{_MEASURE}的?)?{_RULE}(?:现在)?(?:有没有|还)(?:开着?|生效|启用)吗?")

def periodic(grounded):
    """Only a complete recurring trigger, never a partial or bounded request."""
    phrase = grounded.replace(" ", "").rstrip("。！!")
    return (phrase.count(LIMIT) == 1 and phrase.count(POINT) <= 1
            and phrase.count(FIELD) <= 1 and _COMPOSE.fullmatch(phrase) is not None)

def present(grounded):
    """Current state only. The host must still independently authorize a read."""
    phrase = grounded.replace(" ", "").rstrip("。？?")
    return _STATUS.fullmatch(phrase) is not None


# Only used for a bound, immediately preceding and *delivered* write.
# A timestamp or equal numeric value cannot identify its revision.
_PREVIOUS = r"(?:(?:刚才|刚设|刚设置|刚刚|刚刚设|刚才设|刚才设置)的?)?(?:上|这|那)一?条"
_CORRECT = r"(?:改|调)(?:整)?[成为到]"
_NAMED = rf"{POINT}(?:的?{_MEASURE})?的?{_PREVIOUS}"
_REPAIR = re.compile(
    rf"{_REQUEST}(?:把|将)?(?:{_NAMED}|{_PREVIOUS})"
    rf"(?:{_RULE})?(?:我说错了)?{_SEP}{_CORRECT}"
    rf"(?:{_MEASURE})?{LIMIT}{FIELD}?{_WHEN}(?:{_JOIN}(?:{_ALERT}|报))?")

def correction_candidate(text):
    return (len(text) <= 500 and re.search(_CORRECT, text) is not None
            and re.search(_PREVIOUS, text) is not None)

def correction(grounded):
    phrase = grounded.replace(" ", "").rstrip("。！!")
    return (phrase.count(FIELD) <= 1 and phrase.count(POINT) <= 1
            and phrase.count(LIMIT) == 1 and _REPAIR.fullmatch(phrase) is not None)
