"""Optional immediate changes on one exact topic in one registered feed.

Consume the whole utterance, after replacing source and topic with typed
slots. No event body, model output, historical setting or permission is
a command. Other phrasing retains the prior review/clarification path.
"""
import re

from .rule_scope import STANDING
from .topic_intent import QUOTE


_S = "\x01"
_T = "\x02"
# Neither slot is printable. Keep qualifiers outside the slots, including
# anything that could change the recipient, time, channel or action.
_FUTURE = "(?:" + STANDING + "[，, ]*)?"
_PLEASE = r"(?:(?:麻烦|请)你?)?(?:帮我|给我|替我)?"
_END = r"(?:一下|一声)?了?吧?[。！!]?"
_TOPIC = _S + r" *(?:[里中]面?|上)? *的? *" + _T
_WHEN = (_S + r" *(?:[里中]面?|上)? *(?:一旦|一|只要|每次)?"
         r"(?:有|出现|提到|提及|说到|包含|收到) *" + _T + r" *(?:时|的时候)?[，, ]*")
_PING = r"(?:(?:就|都|记得)?(?:请|麻烦)?(?:提醒|叫|喊|通知|告诉|提示)我|就?给我提个醒)"
_NO = r"(?:就)?(?:别|不要|不用|不必|无需|不再)再?"
_ACT = r"(?:关注|留意)"
# Direction is explicit in the utterance. A repeated follow must never
# become an unfollow because the current set happens to contain the word.
_ADD = re.compile(_FUTURE + _PLEASE + r"(?:" + _ACT + r" *" + _TOPIC +
                  "|" + _WHEN + _PING + ")" + _END)
_DROP = re.compile(_FUTURE + _PLEASE + r"(?:(?:取消|停止|" + _NO + ")" + _ACT +
                   " *" + _TOPIC + "|(?:" + _TOPIC + "[，, ]*|" + _WHEN + ")" +
                   _FUTURE + _NO + "(?:" + _PING + "|" + _ACT + "))" + _END)


def direct(names, text, enabled):
    if not enabled or len(text) > 192 or not text.isprintable():
        return None
    # A term belongs to the owner, not a word list. Require explicit
    # boundaries even for unseen languages, punctuation and spaces.
    matches = list(QUOTE.finditer(text))
    if len(matches) != 1:
        return None
    pair = names.grounded(text)
    if not pair or pair[0] not in enabled:
        return None
    match = matches[0]
    if any(x in pair[1] for x in '「」“”"'):
        return None
    rest = text[:match.start()] + _T + text[match.end():]
    masked = names.mask(rest)
    if not masked or masked.count("<来源>") != 1:
        return None
    form = masked.replace("<来源>", _S)
    if _ADD.fullmatch(form):
        return "follow", *pair
    if _DROP.fullmatch(form):
        return "unfollow", *pair
    return None
