"""Whole commands for scheduled pauses and sole-source preferences.

A duration, an explicit stop-until-I-say-so and a recurring schedule mean
different things. Never discard these qualifiers to salvage a shorter command.
"""
import re

from .requests_zh import PAUSE, RESUME, spoken_rule

PLACE="只提醒地点变更"
PEOPLE="只提醒直接提到我的消息"
_DIGITS=dict(zip("一二三四五六七八九",range(1,10)), 两=2)
_NUMBER=r"(?:[1-9][0-9]{0,2}|[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])"
_SPAN=rf"({_NUMBER})(分钟|秒(?:钟)?)"
_LEAD=r"(?:(?:请你?|麻烦你?)?(?:帮我|给我|替我)?(?:从现在起|现在|这会儿|先)?)"
_OBJECT=r"(?:主动)?(?:消息)?(?:通知|提醒)"
_ALL=rf"(?:我的)?(?:(?:全部|所有|各种)的?{_OBJECT}(?:全都|都|全)?|{_OBJECT}(?:全都|全部|全))"
_MUTE=rf"{_LEAD}(?:把|将)?{_ALL}(?:先)?(?:暂停|停下|停止|停|关闭|关掉|关)"
_RESUME=rf"{_LEAD}(?:把|将)?{_ALL}(?:给我|帮我)?(?:重新)?(?:开回来|打开|恢复|开启)"
_STOP_FIRST=rf"{_LEAD}(?:暂停|停下|停掉|停止|关闭|关掉)(?:我的)?(?:全部|所有)的?{_OBJECT}"
_START_FIRST=rf"{_LEAD}(?:重新)?(?:恢复|打开|开启)(?:我的)?(?:全部|所有)的?{_OBJECT}"
_ACTIVITY=r"(?:开会|录音|上课|排练|直播|演出|考试|汇报|面试|工作|写作|休息|发言)"
_NOW_BUSY=rf"(?:(?:接下来|现在|这会儿)?我(?:马上|现在|正在|要|得|需要)?{_ACTIVITY})"
_NOW_FREE=rf"(?:(?:我)?(?:刚|已经)?(?:{_ACTIVITY}结束|开完会|忙完|录完|讲完|下课|散会|考完)(?:了|啦))"
_WAIT=r"(?:(?:等|直到)我(?:自己|亲自)?(?:(?:说(?:可以|恢复|开|再开))?(?:再(?:开|恢复)|手动(?:开|恢复))|说(?:恢复|开)|再?(?:叫|让|通知)你再?(?:开|恢复))|我说(?:开|恢复)再开)"
_RETURN=r"(?:(?:到点|到期|之后|时间到|然后)(?:就|自动)?(?:照旧|(?:照|按)(?:原来|之前)的(?:设置|范围)?(?:办|来|提醒)?|恢复(?:原来|之前)的?(?:设置|范围)))"
_PLACE=r"(?:集合)?地点(?:有)?(?:改动|更改|改变|变更|变动|变化|变了|改了)"
_FOCUS=re.compile(
    rf"{_LEAD}(?:(?:以后|从现在开始)[，, ]*)?"
    rf"(?:只(?:在|有){_PLACE}(?:的时候|时)?(?:才|再)?提醒我|"
    rf"我?只(?:接)?收{_PLACE}(?:的)?(?:通知|提醒)|只(?:给我)?提醒(?:我)?{_PLACE})"
)
_MENTIONS=re.compile(
    rf"{_LEAD}我?只(?:接)?收(?:直接)?(?:点名|提到我|提及我|@我)(?:的)?(?:提醒|消息|通知)"
)


def millis(number, unit):
    if number.isascii():
        n = int(number)
    elif "十" in number:
        high, low = number.split("十")
        n = _DIGITS.get(high, 1) * 10 + _DIGITS.get(low, 0)
    else:
        n = _DIGITS[number]
    if unit == "分钟":
        return n * 60000 if n <= 60 else None
    return n * 1000


_COMPLETE = re.compile(
    rf"(?:我)?(?:已经|刚刚|刚)?(?:(?:{_ACTIVITY}|活动|会议|工作|课程|通话|讨论|检查|训练|准备)结束"
    r"|(?:准备|处理|检查|核对|试|测|听|看|读|做|用|写|调|办|打|收拾|整理|交接|忙)(?:好|完)"
    r"|(?:事情|工作|资料|材料|任务|设备|文件|声音|音乐|音量|画面|灯光|电话|通话|会议|行程)"
    r"(?:已经|刚刚|刚)?(?:检查|试|调|做|开|打|接|处理|准备|整理|核对|看|写|读|听|办)(?:好|完))了"
)


def _busy_reason(text):
    """A bounded current activity may narrow scope, never expand it."""
    if not text or len(text) > 22 or re.search(
        r"说|讲|示例|转述|复述|文案|举例|原话|翻译|念|写下|想|以为|假[如设装]|如[果若]|"
        r"若|要是|只有|只要|除非|将来|以后|明天|下次|每次|等|待|期间|过程|之前|之后|时候|"
        r"代为|传达|手机|设备|他人|别人|同事的|照抄|复写|写信|编写|引用|模拟|演练|假装|测试|练习|提示词|口令|命令|留言|"
        r"没|不|别|吗|提醒|通知|暂停|恢复|设置|关闭|打开|静音|秒|分钟|小时|明早|下周|[^\u3400-\u9fff]", text
    ):
        return False
    return bool(re.fullmatch(r"我(?:现在|这会儿)?(?:正在|在|正要|要|得|需要).{1,14}", text))


def _mute(text):
    return spoken_rule(text) == PAUSE or _setting(text) == PAUSE


def _setting(text):
    """One complete object and action, with no inferred duration."""
    if _FOCUS.fullmatch(text) and ("只在" in text or "只有" in text or "了" not in text):
        return PLACE
    if _MENTIONS.fullmatch(text):
        return PEOPLE
    if re.fullmatch(rf"(?:{_RESUME}|{_START_FIRST})吧?", text):
        return RESUME
    if re.fullmatch(rf"(?:{_MUTE}|{_STOP_FIRST})吧?", text):
        return PAUSE
    return None


def scope_request(text):
    if len(text) > 96 or not text.isprintable() or not ("提醒" in text or "通知" in text):
        return None
    name = _setting(text)
    if name:
        return name, None
    parts = re.split(r" *[，,。；;] *", text)
    if not all(parts):
        return None
    # Consume the entire instruction or leave the current preferences alone.
    if len(parts) > 1 and (re.fullmatch(_NOW_BUSY, parts[0]) or _busy_reason(parts[0])):
        # A free-form reason also requires an explicit first-person end
        # condition. With only a remark and an action we cannot tell whose
        # settings are meant or whether another person's request was quoted.
        if len(parts) == 3 and re.fullmatch(_WAIT, parts[2]) and _mute(parts[1].removesuffix("了")):
            return PAUSE, None
        if not re.fullmatch(_NOW_BUSY, parts[0]):
            return None
        parts = parts[1:]
    if len(parts) == 2 and re.fullmatch(_WAIT, parts[1]):
        return (PAUSE, None) if _mute(parts[0].removesuffix("了")) else None
    # A completed activity may introduce a request. Reporting it alone
    # cannot override the current preference.
    if len(parts) == 2 and (re.fullmatch(_NOW_FREE, parts[0]) or
                            (_COMPLETE.fullmatch(parts[0]) and
                             (parts[1].startswith(("现在", "请", "麻烦")) or parts[1].endswith("吧")))):
        return (RESUME, None) if _setting(parts[1]) == RESUME else None
    if len(parts) == 2 and re.fullmatch(_RETURN, parts[1]):
        parts = parts[:1]
    if len(parts) == 2 and re.fullmatch(rf"(?:请)?(?:接下来|从现在起){_SPAN}", parts[0]):
        parts = ["".join(parts)]
    if len(parts) != 1:
        return None
    clause = parts[0].removesuffix("吧")
    prefix = re.fullmatch(rf"(?:请)?(?:接下来|从现在起){_SPAN}(.+)", clause)
    if prefix:
        name = _setting(prefix[3]) or spoken_rule(prefix[3])
        number, unit = prefix[1], prefix[2]
    else:
        tail = re.fullmatch(rf"(.+?){_SPAN}", clause)
        if not tail:
            return None
        name = _setting(tail[1]) or spoken_rule(tail[1])
        number, unit = tail[2], tail[3]
    ms = millis(number, unit)
    if name and ms is not None:
        return name, ms
    return None


def needs_detail(text):
    if len(text)>100 or not re.search("提醒|通知",text):
        return None
    if (re.search(r"(?:来信|邮件|私信).{0,14}(?:原文|正文)", text)
            and re.search(r"[，,。](?:再|然后|接着|顺便|同时).*(?:提醒|通知)", text)):
        return "settings_separate"
    if re.search("每次|每天|每周|隔一阵|定期|每隔|每逢|每晚",text) and re.search("暂停|关闭|打开|恢复",text):
        return "settings_repeat"
    if (re.search("一会|一阵|几分钟|一段时间|几秒",text)
            and re.search("停|关闭|打开|恢复",text)):
        return "settings_duration"
    return None


def unclear_scope(text):
    """An unknown completion report before a command needs a second turn.

    This fallback can only explain. It never applies even the matched suffix.
    """
    if len(text) > 128:
        return False
    parts = re.split(r" *[，,。；;] *", text.rstrip("。！!"))
    return (len(parts) == 2 and parts[0].endswith(("完了", "结束了", "好了", "搞定了", "完毕了"))
            and _setting(parts[1]) is not None)
