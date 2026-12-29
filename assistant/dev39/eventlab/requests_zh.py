"""Small compositional Chinese grammar for a single explicit, present request.

Scope words and the requested action must account for the entire input. No
extraction of a substring from a longer story. The adapter supplies authority.
"""
import re

PAUSE = "暂停所有提醒"
RESUME = "恢复全部提醒"
END_PAUSE = "解除临时暂停"
PREVIOUS_SCOPE = "恢复之前的提醒设置"


def previous_scope(request):
    """An explicit request for the earlier scope, without guessing from 'as usual'.

    The state machine must check whether the pre-pause scope and the scheduled
    return scope actually agree. An end-of-meeting report alone cannot consent.
    """
    if len(request) > 100 or any(c in request for c in "\r\n"):
        return False
    return re.fullmatch(
        r"(?:(?:我(?:这边)?)?(?:刚刚?|已经)?"
        r"(?:开完会|会开完|会议结束|散会|忙完|下课|回到工位)了[，,。 ]+)?"
        r"(?:(?:现在|从现在起)[，, ]*)?(?:请你?|麻烦你?)?(?:帮我|给我)?"
        r"(?:恢复|还原)(?:到)?(?:我(?:的)?)?(?:之前|原来|暂停前|平时)的?"
        r"提醒(?:设置|范围)(?:吧)?", request
    ) is not None


def end_pause(request):
    """End one active timed mute. Never infer a new lasting preference."""
    if len(request) > 100 or any(c in request for c in "\r\n"):
        return False
    context = _PRESENT.match(request)
    body = _lead(request[context.end():] if context else request)
    return bool(re.fullmatch(
        r"(?:提前)?(?:结束|解除|取消)(?:这次的?)?临时暂停(?:提醒)?(?:吧)?", body
    ))

_ITEM = r"(?:我的)?(?:主动)?提醒"
_ALL = r"(?:所有|全部|全局)的?"
_SCOPE = rf"(?:我的)?{_ALL}(?:主动)?提醒"
_SEND = r"(?:(?:给我|向我)(?:发送?|推送)|(?:发送?|推送)给我)"
_POLITE = r"(?:请你?|麻烦你?|劳驾|拜托你?)"
_FOR_ME = r"(?:帮我|给我|替我)"
_WHEN = r"(?:先|现在|暂时|这会儿|立即|马上)"
_LEAD = re.compile(rf"(?:{_POLITE}|{_FOR_ME}|{_WHEN})[，, ]*")
# Limited, first-person present context. A request can still be used without it.
_PRESENT = re.compile(r"我(?:现在|这会儿|刚)?(?:正?在(?:开会|上课|休息)|"
                      r"(?:要|得|需要)(?:专心|集中精力|安静|休息)(?:一会儿?)?|"
                      r"(?:忙完|下课|下班|散会|有空|回到工位|回来了?)(?:了)?)[，, ]+")
_ACTION = {
    PAUSE: re.compile(r"(?:暂停|停止|关闭|关掉|停掉|停用|关上|停下|关|停)"),
    RESUME: re.compile(r"(?:重新|再)?(?:恢复|开启|打开|启用|开回|开)"),
}


def _lead(text):
    # Require a bounded sequence of independent polite / time particles.
    for _ in range(4):
        match = _LEAD.match(text)
        if not match:
            break
        text = text[match.end():]
    return text


def _action(text, directive):
    for result, verb in _ACTION.items():
        m = verb.match(text)
        if not m:
            continue
        ending = text[m.end():]
        # Bare perfective forms also describe status ("所有提醒关闭了").
        if ending in ("", "一下", "起来", "就好", "就行") or (directive and ending == "了"):
            return result
        if result == RESUME and m.group().endswith("开回") and ending in ("来", "来就行"):
            return result
    return None


def spoken_rule(request):
    if len(request) > 100 or any(c in request for c in "？?「」『』“”\"'\n\r"):
        return None
    context = _PRESENT.match(request)
    text = request[context.end():] if context else request
    permission = re.fullmatch(rf"现在可以(?:把({_SCOPE})都?)?(.+)了", text)
    if permission:
        # "可以...吗" and bare statements without a present instruction stay out.
        verb = permission[2]
        if permission[1]:
            return _action(verb, True)
        for result, pattern in _ACTION.items():
            if re.fullmatch(rf"{pattern.pattern}{_SCOPE}", verb):
                return result
        return None

    final_particle = text.endswith("吧")
    text = text.removesuffix("吧")
    body = _lead(text)
    front = text[:len(text) - len(body)]
    directive = final_particle or bool(re.search(rf"{_FOR_ME}|{_POLITE}", front))
    # Strong negative quantifiers license a prohibition. "不要发全部" might
    # only mean "send some", and "不要关" must never become a mute.
    never = r"(?:先|暂时)?(?:别|不要)再?"
    if (re.fullmatch(rf"{never}{_SEND}任何{_ITEM}了?", body)
            or re.fullmatch(rf"{never}(?:发|发送|推送)任何{_ITEM}给我了?", body)
            or re.fullmatch(rf"(?:什么|任何|所有|全部|一条|一个)的?{_ITEM}(?:都|也){never}{_SEND}了?", body)):
        return PAUSE
    if re.fullmatch(rf"(?:继续|重新){_SEND}{_SCOPE}", body):
        return RESUME

    # Verb followed by object. A completed action needs evidence of a request.
    for result, action in _ACTION.items():
        m = action.match(body)
        if m:
            tail = body[m.end():]
            if directive:
                tail = tail.removeprefix("了")
            if re.fullmatch(rf"(?:一下)?{_SCOPE}", tail):
                return result

    # Object followed by verb. Either side of 提醒 can carry the quantifier.
    has_ba = body.startswith("把")
    body = body.removeprefix("把")
    direct = re.fullmatch(rf"({_SCOPE})[，, ]*(.+)", body)
    bare = re.fullmatch(rf"({_ITEM})[，, ]*(.+)", body)
    if not direct and not bare:
        return None
    rest = (direct or bare)[2]
    verb = _lead(rest)
    quantifier = re.match(r"(?:全都|全部|全|统统|一律|都)", verb)
    if not direct and (not quantifier or quantifier.group() == "都"):
        return None
    if quantifier:
        verb = _lead(verb[quantifier.end():])
    local = rest[:len(rest) - len(verb)]
    return _action(verb, directive or has_ba or bool(re.search(rf"{_FOR_ME}|{_POLITE}", local)))


# Additional variants apply to whole requests only, never after peeling a duration.
_NOW = re.compile(
    r"(?:(?:可以了[，, ]+)?从现在(?:起|开始)|本轮(?:对话|会话)?|这次(?:对话|会话)|接下来)[，, ]*"
)
_POP = r"弹(?:出(?:来)?)?"
_NONE = re.compile(
    rf"(?:任何|什么|一条|一个){_ITEM}(?:也|都)(?:先|暂时)?(?:别|不要)再?(?:给我)?{_POP}了?"
)
_AGAIN = re.compile(
    rf"(?:所有的?|全部的?|每一?条){_ITEM}都?(?:再|继续)?照常(?:{_POP}|{_SEND})"
)
_UNMUTE = re.compile(
    rf"(?:不用|不必|无需)再?静音了[，, ]+(?:把)?{_ITEM}都(?:重新)?(?:恢复|打开|开启)吧"
)


def ambiguous(request):
    """Extra guard for untimed all-reminder switches only."""
    text = request.strip().rstrip("。！!")
    # After a first-person clause, 把 + verb + 了 can report what the
    # speaker already did. Require a direct request rather than acting on it.
    context = _PRESENT.match(text)
    if context:
        body = text[context.end():]
        if (re.fullmatch(r"(?:现在|先|暂时)?把.+了吧?", body)
                and not re.search(rf"{_FOR_ME}|{_POLITE}", body)
                and (text.startswith("我刚") or not body.endswith("吧"))):
            return True
    # "本轮所有提醒都关了吧" can ask for confirmation, even without a question mark.
    return "一会" in text or (text.endswith("了吧") and not re.search("把|别|不要", text))


def expanded_rule(request):
    """Return a canonical, untimed all-reminders command or None."""
    if len(request) > 100 or any(c in request for c in "\r\n") or ambiguous(request):
        return None
    text = request.strip().rstrip("。！!")
    # Only consume a context already understood at the start of the user's turn.
    context = _PRESENT.match(text)
    if context:
        text = text[context.end():]
    if _PRESENT.match(text):
        return None
    now = _NOW.match(text)
    if now:
        text = text[now.end():]
    text = text.replace("我这边的", "我的")
    # Preserve the old checks on word order, scope and statements of past fact.
    old = spoken_rule(text)
    if old in (PAUSE, RESUME):
        return old
    if _UNMUTE.fullmatch(text):
        return RESUME
    body = _lead(text)
    lead = text[:len(text) - len(body)]
    body = body.removesuffix("吧")
    if _NONE.fullmatch(body):
        return PAUSE
    # A bare observation that messages arrive normally is not a request.
    directive = text.endswith("吧") or re.search(r"请|麻烦|帮我|替我|劳驾|拜托", lead)
    send_now = now and "从现在" in now[0] and "给我" in body
    if (directive or send_now) and _AGAIN.fullmatch(body):
        return RESUME
    return contextual_switch(request)


# Deliberately closed discourse markers. An open-ended background can introduce
# another person's order, a conditional or a future time, even if it ends in 了.
_NOW_ONLY = re.compile(
    r"(?:现在就?|这会儿|立刻|马上|立即|就现在|从现在(?:起|开始)|本轮(?:会话|对话)?|"
    r"好(?:了|的)|算了|可以了|行了|我(?:这边)?(?:准备好|有空|忙完|想好|可以)(?:了|啦))"
)
_EXPLICIT = re.compile(rf"{_FOR_ME}|{_POLITE}")
_MODIFIER = re.compile(rf"(?:{_FOR_ME}|{_POLITE}|现在就|现在|立刻|马上|先|暂时|还是|赶紧|这会儿)")
_UNIVERSAL = r"(?:所有|全部|全局|各种|每一?(?:种|条|个))的?"
_OBJECT = rf"(?:我的)?{_UNIVERSAL}(?:主动)?提醒"
_TELL = r"(?:(?:给我|向我)?(?:发送?|推送|弹(?:出来?)?)|(?:发送?|推送|弹出?)给我)"
_DENY = r"(?:先|暂时)?(?:别|不要|不用|不必|无需)再?"
_DISTRIBUTIVE = r"(?:什么|任何|哪种|每一?种|一条|一个)的?"


def _modifiers(text):
    for _ in range(4):
        m = _MODIFIER.match(text)
        if not m:
            break
        text = text[m.end():]
    return text


def _switch_body(text, context):
    if not re.fullmatch(r"[\u3400-\u9fff]{3,54}", text):
        return None
    # Negative instructions about sending are allowed only with explicit
    # quantification. A prohibition on muting never grants permission to unmute.
    body = _modifiers(text.removesuffix("吧"))
    if (re.fullmatch(rf"(?:{_DISTRIBUTIVE}{_ITEM}|{_OBJECT}(?:一条)?)(?:都|也){_DENY}{_TELL}了?", body)
            or re.fullmatch(rf"{_DENY}(?:给我|向我)?(?:发送?|推送|弹出?)任何{_ITEM}(?:给我)?了?", body)
            or re.fullmatch(rf"(?:什么|任何)事(?:情)?都{_DENY}提醒我了?", body)):
        return PAUSE
    if re.fullmatch(r"(?:什么|任何)事(?:情)?都(?:现在)?可以(?:继续|照常|接着|重新)提醒我了", body):
        return RESUME

    polite = bool(_EXPLICIT.search(text))
    emphatic = text.endswith("吧")
    perfect = text.removesuffix("吧").endswith("了")
    if perfect and not polite:
        # Don't convert "我刚下课，把所有提醒都开了" into a command.
        if not (emphatic and "先" in body and "刚" not in context):
            return None

    # Compose the scope, then normalize only matched particles. The whole
    # remaining verb or whole verb-object phrase still has to be recognized.
    if not body:
        return None
    if re.fullmatch(rf"{_OBJECT}都?(?:再|继续)?照常{_TELL}", body):
        return RESUME if polite or emphatic else None
    if re.fullmatch(rf"(?:重新|继续|照常|接着){_TELL}{_OBJECT}", body):
        return RESUME if polite or emphatic or "给我" in text else None
    direct = re.fullmatch(rf"(?:把|将)?({_OBJECT}|{_ITEM})(.+)", body)
    if direct:
        noun, rest = direct.groups()
        action = _modifiers(rest)
        quantifier = re.match(r"(?:全都|全部|全|统统|一律|都)", action)
        if not re.fullmatch(_OBJECT, noun):
            if not quantifier or (quantifier[0] == "都" and not (polite or emphatic or body.startswith("把"))):
                return None
        if quantifier:
            action = _modifiers(action[quantifier.end():])
        if re.fullmatch(r"(?:再|重新)?开(?:上|回来|回去)(?:一下|就好|就行)?", action):
            return RESUME
        return _action(action, polite or emphatic)
    for result, pattern in _ACTION.items():
        if re.fullmatch(rf"{pattern.pattern}(?:一下)?{_OBJECT}", body):
            return result
    return None


def contextual_switch(request):
    """Additional whole-utterance forms. Never infer or discard a duration."""
    if "提醒" not in request or len(request) > 100 or not request.isprintable():
        return None
    parts = re.split(r"[，,] *", request.strip().rstrip("。！!"))
    if len(parts) == 1:
        return _switch_body(parts[0], "")
    if len(parts) != 2:
        return None
    left, right = parts
    if _NOW_ONLY.fullmatch(left):
        return _switch_body(right, left)
    return None
