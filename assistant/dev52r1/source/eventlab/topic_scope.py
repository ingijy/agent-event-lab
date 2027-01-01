"""Resolve one public feed before proposing any change to a personal rule.

All paths below are read-only. An offer still needs the original recipient,
a fresh revision and an explicit selection. Only topic_rule.direct and the
ordinary exact SDK forms can make immediate changes on initial submission.
"""
from dataclasses import dataclass
import re

from .topic_intent import QUOTE, _contains
from .topic_bare import eligible, propose as propose_bare


@dataclass(frozen=True)
class Review:
    kind: str
    term: str = ""
    question: str = ""


# Extract *spans*, not a known vocabulary of subjects. A request does not
# license shortening or completing a term. Stop at a syntactic boundary.
_DELIM = r"(?=[，,。！!；;]|$)"
_SPAN = r"([^，,。；;？！!?：:「」“”\x00-\x1f]{2,64}?)"
_DEFINE = re.compile(r"(?:关键词|关注词|提醒词|原词)(?:[，, ]*)"
                     r"(?:叫|用|为|是|就?设[为成]?|[:：]) *" + _SPAN + _DELIM)
_CONDITION = re.compile(r"(?:提到|说到|提及|包含|出现|写着|写了|带有) *" + _SPAN +
                        r" *(?=的(?:消息|来信|通知)|的?时候|时[，, ]|就(?:[给提通告喊叫])|" + _DELIM + ")")
_RULE = re.compile(r"关注|留意|提醒|关键词|订阅|通知|推送")
_REMOVE = re.compile(r"取消|撤(?:销|下|掉|了)|去掉|移除|删(?:掉|除)|退订|关(?:掉|闭)|别再|不再")
_ADD = re.compile(r"加(?:入|个|一|到)|添[加上]|设(?:成|为|个)|(?:请|我|想)关注")
_QUERY = re.compile(r"[？?]|吗[。!！]?$|哪[些个条项]|什么|多少|查[看询查]|看看|[开关]着|开没开")
_CAUTION = re.compile(r"如何|怎么|翻译|转述|例如|例子|解释|别(?!再)|先不|不要|未必|不想|假如|如果说|暂时|一次性|仅限|只在|才算|截止|[你他她]的")
_BRANCH = re.compile(r"还是|或者")
_ONE = re.compile(r"选[一1](?!下)|择一|其中一|中的一|[选留]其一|只(?:能|想|要|允许|打算|准备)?(?:留|选|挑|保留|关注|订阅|盯)?[一1][项个条种]")
_EDIT = re.compile(r"替换|更换|换(?:词|成|为|掉|个|一个)|改(?:成|为|用|词)|调整(?:关注词|关键词|提醒词|原词)")
_LINK = re.compile(r" *(?:替换|更换|换|改)[成为] *")
_UNCERTAIN = re.compile(r"还是|或|要么|犹豫|拿不准|纠结|没想好|不确定|[？?]")
_STATE = re.compile(r"关注的是|订阅的是|查看|查询|查查|看看|[开关]着|开没开|有没有|是否已|当前|现在")
_NEGATED = re.compile(r"不(?:是|选|再|换|改|更换|取消|删除|退订|移除)|并非|都不|无需|别再|假设|举例|比如|引用")
_MARK = re.compile(r'[「」“”"]')
_JOIN = re.compile(r" *(?:[，,、] *)?(?:还是|或者|或是|抑或|以及|和|与|及|或|/)? *")
_SPLIT = re.compile(r" *(?:还是|或者|或是|抑或|以及|和|与|及|或|、) *")
_FRAME = re.compile(r"^(?:请|帮|我|想|替|给|把|将|从|在|的|选|挑|原词|候选|要么)|(?:哪个|选项|之间|里面|其中|都)$")
_COUNT = re.compile(r"([二两三四五六七八九十0-9]+)选一")
_BREAK = re.compile(r"[，,。！!；;？?：:]")
_NUMBERS = {2: ("二", "两", "2"), 3: ("三", "3"), 4: ("四", "4")}


def _context(text):
    """An unexplained clause or another list separator may hide a mixed-in option."""
    if _SPLIT.search(text) or "/" in text:
        return False
    return all(part.strip() in ("", "呢", "吗", "呀", "吧", "啊") or "<来源>" in part
               or _RULE.search(part) or _ONE.search(part)
               or _EDIT.search(part) or _REMOVE.search(part) or _FRAME.search(part.strip())
               for part in _BREAK.split(text))


def _choices(masked, quoted):
    """Reproduce complete owner spans only. Never shorten a long list or infer missing words."""
    if quoted:
        if (len(quoted) < 2 or not _context(masked[:quoted[0].start()])
                or not _context(masked[quoted[-1].end():])
                or any(not _JOIN.fullmatch(masked[a.end():b.start()]) for a, b in zip(quoted, quoted[1:]))):
            return ()
        words = [next(w for w in m.groups() if w) for m in quoted]
    else:
        # Bare labels must occupy a whole delimited clause, not part of a request.
        groups = []
        for clause in _BREAK.split(masked):
            parts = _SPLIT.split(clause.strip())
            if len(parts) > 1:
                groups.append(parts)
            elif not _context(clause):
                return ()
        if len(groups) != 1:
            return ()
        words = groups[0]
        if any(not re.fullmatch(r"[\w.+#-]{2,64}", w) or _FRAME.search(w) or _RULE.search(w)
               or _REMOVE.search(w) or _EDIT.search(w) or _ONE.search(w) for w in words):
            return ()
    if not 2 <= len(words) <= 4:
        return ()
    if any(n not in _NUMBERS[len(words)] for n in _COUNT.findall(QUOTE.sub(" ", masked))):
        return ()
    # Match the existing explicit selection contract, including token boundaries.
    left, right = masked.split("<来源>")
    for word in words:
        if (word != word.strip() or _MARK.search(word) or "<" in word or ">" in word
                or sum(word in p for p in (left, right)) != 1):
            return ()
        side = left if word in left else right
        if side.find(word) != side.rfind(word) or not _contains(side, word):
            return ()
    return words


def _clarification(masked, outside, quoted):
    """Handle alternatives before a single fresh word can win a neutral proposal."""
    if _MARK.search(outside):
        return "请用成对的引号标出一个完整原词。"
    switch = _EDIT.search(outside) and _REMOVE.search(outside) and _UNCERTAIN.search(outside)
    linked = len(quoted) == 2 and _LINK.fullmatch(masked[quoted[0].end():quoted[1].start()])
    choice = _ONE.search(outside)
    scoped = quoted or _RULE.search(outside) or _REMOVE.search(outside)
    branches = (_BRANCH.search(outside) or scoped and re.search(r"或(?!许)|要么|、", outside)
                or (quoted or _REMOVE.search(outside)) and re.search(r"[和与]", outside))
    if not (switch or choice or branches or len(quoted) > 1 and not linked):
        return None
    if _CAUTION.search(outside.replace("要不要", " ")) or _NEGATED.search(outside):
        return "请明确是否要改关注，若要改，请单独说明操作和一个原词。"
    if switch:
        return "你想更换关注词，还是取消原关注？若要更换，请分别指出原词和新词。"
    if (not choice and _STATE.search(outside) and _QUERY.search(outside)
            and not _REMOVE.search(outside)):
        return None
    words = _choices(masked, quoted)
    if words:
        options = "、".join(f"「{word}」" for word in words)
        return f"你指的是{options}中的哪一个原词？"
    if _REMOVE.search(outside) and len(quoted) < 2:
        return "你想保留原设置，还是取消一项关注？请先明确选择。"
    return "要处理哪一个原词？请用引号单独标出，再说明要做的操作。"


def review(names, source, text, masked, topics):
    """Return a reversible suggestion, an answer or a question. No magic toggle."""
    if text.startswith(("问 ", "查来信 ", "只查一次", "改答 ", "选词 ")):
        return None
    if not source or not masked or masked.count("<来源>") != 1:
        return None
    if len(text) > 160 or not text.isprintable():
        # Do not fall through to a single quoted proposal from an invalid list.
        return Review("ask") if _MARK.search(text) else None
    outside = QUOTE.sub(" ", masked)
    quoted = list(QUOTE.finditer(masked))
    question = _clarification(masked, outside, quoted)
    if question:
        return Review("ask", question=question)
    active = tuple(t for s, t in topics if s == source)
    removing = bool(_REMOVE.search(outside))
    if _CAUTION.search(outside):
        return Review("ask", question="请明确是查询、追加还是取消关注。")
    if _QUERY.search(outside):
        if removing or len(quoted) > 1:
            return Review("ask", question="请明确是查看设置还是修改关注。")
        return Review("status") if _RULE.search(outside) else None
    if len(quoted) > 1:
        return None
    if quoted:
        pair = names.grounded(text)
        if not pair or pair[0] != source:
            return Review("ask")
        term = pair[1]
        adding = bool(_ADD.search(outside))
        if removing and adding:
            return Review("ask", question="请明确要追加还是取消。")
        if removing and term not in active or adding and term in active:
            return Review("unchanged")
        return None

    # Unquoted removals always require a complete match to one active rule.
    # An inexact span must never select a shorter existing subscription.
    pair = propose_bare(names, source, text, masked, active)
    if pair:
        return Review(*pair)
    if removing:
        return Review("ask", question="要移除哪一项？请指出当前关注的一个原词。")
    if not _RULE.search(masked):
        return None
    # A bounded mention or an explicit definition may still identify
    # one exact span. Do not remove timing, recipients or negation.
    if not eligible(outside):
        return Review("ask", question="要关注这个原词吗？如果还有限制，请先说明。")
    candidates = {m[1].strip() for pattern in (_DEFINE, _CONDITION)
                  for m in pattern.finditer(masked)}
    if len(candidates) != 1:
        return None
    term = candidates.pop()
    if (re.search(r"以及|或者|..与..|[和或、<>\"]", term) or
            names.grounded(text, term) != (source, term)):
        return Review("ask", question="请用引号标出一个完整原词。")
    if term in active:
        return Review("unchanged")
    return Review("follow", term)
