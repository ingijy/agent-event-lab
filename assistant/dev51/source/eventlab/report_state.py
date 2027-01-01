"""A positive retrospective per clause. False leaves attention undecided.

Do not infer who receives a document or whether an old assignment was
delivered from the language of a report. The caller checks both."""

import re


_CUT = re.compile(r"[，,。；;！!]+")
_ASIDE = re.compile(
    r"(?:谢谢|多谢|感谢)(?:你|您|大家)?(?:之前|一直)?的?(?:帮忙|帮助|支持|配合|关心|惦记|提醒|协助)?|"
    r"(?:你|您|大家)?辛苦[你您]?[了啦]|[你您]放心吧?|"
    r"(?:仅供|只供|仅作|供)[你您]?(?:参考|知悉|留存|备案)|请(?:知悉|悉知|放心)|"
    r"(?:此|本|这[条份封])?(?:信|邮件|消息|记录)?(?:仅供|只供|仅作|留[个作]?)(?:存档|归档|备查|记录|底)|"
    r"(?:发|给|送)(?:给)?[你您](?:一份|一条|个)?(?:留个?底|备查|存档|(?:\w{0,4})记录)|"
    r"(?:劳[您你]挂心|麻烦[你您]了|告知一声)|"
    r"[你您]?(?:无需|无须|不用|不必|不需要)[你您]?再?(?:回复|答复|处理|办理|跟进|参与|操作|确认|过问)"
)
_TIME = r"(?:之前曾|之前|此前|原先|先前那次|先前|上次|前天|昨天|昨日|昨晚|刚才|早先|早上|上午|前几天|曾经|曾)"
# Remove only the relation that is actually explained. A second reference
# to the reader must be accounted for separately, even in the same clause.
_ASKED = re.compile(
    rf"^{_TIME}?[你您]{_TIME}?(?:"
    r"(?:拜托|委托|交代|交待|嘱咐|吩咐|麻烦|托|叫|请|让|交给|希望|要求)(?:我们|我|他们|她们|他|她|同事)|"
    r"提到|提过|提出|说过|交代|交办|嘱咐|托付|发来|(?:要|提|说)(?=的))"
)
_PREVIOUSLY_ASSIGNED = re.compile(
    rf"^(?:原本|原来|本来|原先|此前|之前|先前|上次|昨天)(?:是)?(?:让|要|请|交给|由|托)[你您]"
)
_FOR = re.compile(r"(?:帮|替|(?<!交)代|(?<![改转变因])为)[你您]")
_ACTOR = re.compile(r"我们?|[他她][们人]?|别人|对方|有人|同事|大家|经办人|负责人|专人|[小老][\u4e00-\u9fff]|[\u4e00-\u9fff][哥姐]")
_PAST = re.compile(r"已|早就|刚刚|刚才")
_OPEN = re.compile(
    r"[你您未没不别否若但需待缺再仍尚须应请吗呢么吧]|本人|还要|还得|还有|还差|剩|等|"
    r"劳驾|麻烦|拜托|务必|记得|希望|让|快|马上|抓紧|提醒|差|才[能可]|[想要得该须]|"
    r"会(?=办|处|做|完|再|由|帮|替|签|给|去|在|提交|交|发|来|按)|帮我|替我|交代|其他|"
    r"现在|接着|接下来|随后|之后|然后|明天|今晚|下次|届时|到时|将|准备|打算|计划|继续|正在|即将|争取|"
    r"如果|假如|除非|条件|一旦|只要|的话|才能|可能|也许|大概|估计|应该|恐怕|好像|似乎|"
    r"听说|据说|转述|转发|原文|是否|如何|怎么|为何|能否|可否|哪里|哪个|谁|"
    r"另|不过|然而|重[开启新]|变更|改[回为由成派期]|分配|指派|移交|接手|轮到|交接|安排|催|限时|之前|必须|"
    r"又|新|突然|重来|更改|撤|取消|作废|失效|过期|无效|有变|出错|异常|失败|出事|故障|"
    r"权限被拒|不足|催促|急需|即刻|立即|限期|出问题|有问题|稍后|先把|跟进|待办|"
    r"权限|授权|开通|许可|批准|擅自|私自|同意|签名|签字|签署|代签|冒用|代表|全权|删除|转账"
)
# A disclaimer about replying does not cancel a warning, deadline or incident.
_ATTENTION = re.compile(
    r"危险|风险|紧急|加急|告急|警[告报示]|报警|告警|预警|超时|截止|到期|损坏|丢失|遗漏|中断|"
    r"失火|火警|受伤|故障|异常|未通过|失败|泄露|失联|被盗|出错|停电|断电|停机|停运|阻塞"
)


def needs_attention(text):
    return bool(_ATTENTION.search(text))


# Require a terminal result, never just a change of state marked by 了.
_RESULT = re.compile(
    r"(?:处理完毕|办理完毕|完毕|完成|办妥|办结|结清|妥当|搞定|解决|结束|签收|归档|存档|留档|收尾|"
    r"(?:处理|办理|核对|整理|检查|确认|登记|提交|[\u4e00-\u9fff])(?:好|完|妥|齐|牢)|"
    r"(?:交|寄|送|退|发|收)(?:回去|回|还|出去|出|给我|给我们|给对方|给他们|给她们|给大家|给同事)|送达|送到|(?:归位|领走|取走|写回|运走|寄出))$"
)
_PERFORMED = re.compile(r"(?:处理|办理|核对过|核实过|确认过|检查过|办过|处理过|提交|递交|交上去|收下)$")
_ADVERB = re.compile(rf"{_TIME}|已经?|早就|刚刚?|也|均|都|全[部都]?|一并|顺利|代为|亲自|妥善|一起")


def report_only(text: str) -> bool:
    """Require a resolved predicate for every topic and independent past evidence."""
    if not 0 < len(text) <= 256 or not text.isprintable() or needs_attention(text) or re.search(
        r"""["'‘’“”「」『』《》?？:：…()（）@]""", text
    ):
        return False
    parts = [p.strip() for p in _CUT.split(text.strip().rstrip("。！!"))]
    if len(parts) > 6:
        return False
    pending = None
    supported = False
    for part in parts:
        if not part or len(part) > 48:
            return False
        if _ASIDE.fullmatch(part) and not re.search(r"[待需得请]你|请[你您]|务必|还[有差]|重新|签字", part):
            if pending:
                return False
            continue
        transfer = _PREVIOUSLY_ASSIGNED.match(part)
        request = transfer or _ASKED.match(part)
        body = part[request.end():] if request else part
        if _OPEN.search(_FOR.sub("", body).replace("申请", "申").replace("别人", "他人")):
            return False
        if request:
            if pending or "的" not in body:
                return False
            body = body.partition("的")[2]
        by_proxy = bool(_FOR.search(body))
        body = _FOR.sub("", body)
        observed = body.endswith(("了", "啦"))
        stem = body[:-1] if observed else body
        result = _RESULT.search(stem)
        # A completed action followed by its object. A free-standing "了"
        # can announce a new situation, so require explicit agency too.
        if not result and by_proxy and observed:
            result = re.search(r"[\u4e00-\u9fff]{1,3}过[^，。！]{1,10}$", stem)
        if not result and (observed or _PAST.search(stem)):
            result = _PERFORMED.search(stem)
        if not result:
            if not request or len(body) > 10 or _PAST.search(body):
                return False
            pending = "other" if transfer else "request"
            continue
        head = stem[:result.start()]
        actor = bool(_ACTOR.search(head))
        past = bool(_PAST.search(head))
        if pending:
            # “你托我办的事，旧单已办妥” does not resolve the detached topic.
            subject = _ADVERB.sub("", head)
            if subject and not _ACTOR.fullmatch(subject.removeprefix("由")):
                return False
        if (pending == "other" or transfer) and not actor:
            return False
        if not (past or observed):
            return False
        supported |= past or (observed and bool(actor or by_proxy or pending or request))
        pending = None
    return supported and pending is None
