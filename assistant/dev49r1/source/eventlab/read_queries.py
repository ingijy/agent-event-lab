"""Recognize explicit, single-turn reads. Never infer authority from quoted text."""
import re


_NOW = r"(?:当前|现在|目前)"
_TARGET = r"(?:(?:全部|所有|全局)的?)?(?:主动)?提醒"
_CHANGE = r"(?:暂停|恢复|开启|打开|关闭|关掉|停|开|关)"
_DONE = r"了(?:吗|么|没|没有)"
_POLICY = re.compile(
    rf"(?:{_NOW}的?|我{_NOW}?的?|{_NOW}我的?)?(?:"
    rf"提醒(?:设置|范围|偏好|状态){_NOW}?(?:是什么|是怎样的|怎么样|如何|是怎么设置的|有哪些)"
    rf"|提醒{_NOW}?是什么状态|会收到(?:哪些|什么)提醒|会提醒我(?:什么|哪些事情?))"
)
_STATUS = re.compile(
    rf"{_NOW}?(?:(?:你|我的?){_NOW}?)?(?:"
    rf"(?:是否|是不是)已(?:经)?(?:帮我)?{_CHANGE}了?{_TARGET}"
    rf"|(?:已(?:经)?)?(?:帮我)?{_CHANGE}(?:{_TARGET}{_DONE}|了{_TARGET}[吗么])"
    rf"|(?:已(?:经)?)?(?:帮我)?把?{_TARGET}{_NOW}?都?(?:"
    rf"(?:是否|是不是)(?:已(?:经)?)?{_CHANGE}了?"
    rf"|(?:已(?:经)?)?{_CHANGE}{_DONE}"
    r"|还?(?:开着|关着|暂停中)[吗么]))"
)

# Require one recent item and a grammatical link to its content. No topic or
# entity vocabulary. A bare topic, a plural reference, or a second clause stays out.
_LETTER = re.compile(
    r"(?:(?:(?:刚才|刚刚)(?:收到|发来)?|刚(?:收到|发来|来))(?:的?那一?[条封]|的)"
    r"|上一?[条封])(?:私信|来信|邮件)"
)
_FACT = re.compile(
    r"(?:(?:里面?|中)?(?:具体)?(?:说|写|讲|提到)(?:了|的|着)?[，, ]*"
    r"|(?:里面?|中)[，, ]*|的|是(?!否)|让我|叫我|要我|要求我?|通知我|内容|原文)"
    r"[\u4e00-\u9fff0-9]{0,24}"
    r"(?:谁(?:了|[\u4e00-\u9fff]{1,3}的)?|(?:何时|何处|什么|多少|啥)[\u4e00-\u9fff]{0,3}"
    r"|[哪几][\u4e00-\u9fff0-9]{1,7})呢?"
)
# Exclude nested references, hypotheticals and requests for another action.
# Match constructions rather than individual characters that occur inside nouns.
_OTHER_TASK = re.compile(
    r"[上下前后另]一?[封条]|私信|来信|邮件|引[用述]|如果|假[如设定装]|倘若?|若|要是|的话|"
    r"转[发给述寄交到]|翻[译成为]|译|改[写成为]|重写|润色|写成|口吻|用.{1,5}[语文](?:说|写)|"
    r"请[问你把将给发回列]|帮我|麻烦|告诉|回复|回信|[发寄][给到往我出]|发送|外发|分享|抄送|"
    r"试着写|什么意思|怎么|如何|暂停|恢复提醒|"
    r"只|仅|不要|不必|不用|别(?!人)|不许|不准|不看|不想|不能|不[读念显展贴引]|勿|无需|无须|禁止|"
    r"保密|隐藏|省略|略去|屏蔽|脱敏|遮[掉挡住]|截去|去掉|概括|总结|字数|行数|长度|几段|几行|几个字"
)


# Bind a compound read to exactly one explicitly recent letter. The whole
# utterance must be a read. A quoted request or a second task is not consent.
_SPECIFIC = re.compile(
    r"(?:(?:刚才|刚刚|刚收到|刚才收到|最近|最新)(?:的?[那这]一?[条封]|一?[条封])"
    r"|(?:刚才|刚刚|刚收到|最新|最近)(?:有人)?(?:直接)?(?:点名|(?:@|提到|发给)了?)我(?:的|那一?[封条])"
    r"|上一?[条封]|最新的那一?[封条])(?:私信|来信|邮件)"
    r"[，, ]*(?:最新(?:的)?那一?封)?(?:里|中|的)?(?:原文|原话|内容|具体内容|具体)?"
    r"(?:是?怎么(?:说|写|讲)的?|写了什么|说了什么|是什么|说的是什么|(?:让|叫|要)我(?:做|干)什么|有何要求)"
    r"(?:呢|吗)?(?:[？?。，, ]+(?:现在|目前|那)?(?:我|这件事我)?(?:还|接下来|下一步)?"
    r"(?:需不需要|需要|是否需要|用不用|要不要|要|应该|该|得|应当)?"
    r"(?:交给谁|找谁|做什么|怎么做|怎么处理|负责什么|去哪里|去哪个地方|继续做|执行|处理|去|回复|联系谁)(?:吗|呢)?)?"
)
_ACTION_READ = re.compile(
    r"(?:刚刚?才?(?:收到|发来)?的?那一?[条封]|上一?[条封]|最新的?那一?[条封])"
    r"(?:私信|来信|邮件)(?:中|里|的)?[，, ]*(?:接下来|现在|下一步)?(?:我|对我来说)"
    r"(?:还|接下来|下一步)?(?:需要|要不要|该|应该|要|是否需要|还要)"
    r"(?:做什么|交给谁|找谁|去哪里|做哪些事|处理|怎么处理|回复)(?:吗|呢)?"
)


_SHOW_ORIGINAL = re.compile(
    rf"(?:请你?|麻烦你?)?(?:把|将){_LETTER.pattern}的?(?:全文|原文|正文|原话)"
    r"(?:给我看(?:看|一下)?|读给我听|念给我听|展示给我|显示出来)吧?"
)


_CURRENT_POLICY = re.compile(
    r"(?:(?:帮我|给我)(?:看一下|看看|查一下)[，, ]*)?"
    r"(?:(?:我)?(?:这会儿|此刻|当前|现在|目前)(?:我)?(?:的)?|我的?)"
    r"(?:提醒(?:设置|范围)?(?:是什么|怎么样|是怎么(?:设|设置)的)|"
    r"(?:都)?(?:能|会|可以)?(?:接)?收(?:到)?(?:哪些|什么)(?:通知|提醒)|"
    r"(?:开着|开了|开启了)(?:哪些|什么)提醒|(?:哪些事|什么事)(?:情)?会提醒我)"
)

_SETTING_NOW = re.compile(
    rf"(?:(?:刚刚?|刚才)(?:查|读|念|看|问)完(?:了)?(?:那|这)一?封(?:邮件|信)?[。 ，,]+)?"
    rf"(?:(?:我)?{_NOW}的?|{_NOW}?我的?)?(?:所有|全部)?(?:消息)?(?:通知|提醒)"
    rf"(?:设置|范围|状态)?{_NOW}?(?:都|还|仍然?)?(?:"
    r"(?:是)?什么状态|是什么|怎么样|有哪些|"
    r"(?:开着|关着|停着|暂停中|暂停着)(?:呢|吗|么|还是(?:开着|关着|停着|暂停中)))"
)


def mail_policy(question):
    """Permission questions get a local explanation, never a document."""
    if len(question) > 128 or not re.search(r"来信|邮件|消息|私信|封信|[那这]一?封", question):
        return False
    if not re.search(r"按|照|设置|破例|权限|暂停|照旧|允许|例外", question):
        return False
    return bool(re.search(r"(?:能否|能不能|能|可以|允许)(?:再|给我|帮我)?(?:念|看|查|读|听)"
                          r"|(?:别|不(?:要|用)?|无须)(?:再)?破例", question))


def classify(question: str) -> str | None:
    """Return only a read intent; resolving current scope belongs to the caller."""
    text = question.strip().rstrip("？?。")
    if text.startswith("请问"):
        text = text[2:].lstrip("，, ")
    if _SETTING_NOW.fullmatch(text) or _POLICY.fullmatch(text) or _STATUS.fullmatch(text) or _CURRENT_POLICY.fullmatch(text):
        return "settings"
    if mail_policy(text):
        return "settings_mail"
    if _SPECIFIC.fullmatch(text) or _ACTION_READ.fullmatch(text) or _SHOW_ORIGINAL.fullmatch(text):
        return "inbox"
    match = _LETTER.match(text)
    if match:
        tail = text[match.end():]
        if re.fullmatch(r"的?(?:原文|内容)呢", tail):
            return "inbox"
        if _FACT.fullmatch(tail) and not _OTHER_TASK.search(tail):
            return "inbox"
    return None
