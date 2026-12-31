"""A source-specific switch. Accept a complete command, or explain without changing it."""
from dataclasses import dataclass
import re

from .scope_request import (_ACTIVITY, _COMPLETE, _NOW_BUSY, _NOW_FREE, _RETURN, _SPAN,
                            _WAIT, millis)


@dataclass(frozen=True)
class MailSetting:
    pause: bool
    milliseconds: int | None = None


# Only the host's inbox. Group mentions and low-water warnings are different sources.
_MAIL = r"(?:电子邮件|邮件|来信|信件|收信|邮箱|信箱)"
_TOPIC = rf"{_MAIL}(?:的)?(?:消息|新信)?(?:提醒|通知|推送|提示)"
_SCOPE = r"(?:我的)?(?:(?:所有|全部|每封|每一封)的?)?(?:新到的?|新来的?|新)?"
_ALL = r"(?:全都|都|全部|统统|全)?"
_POLITE = r"(?:(?:请你?|麻烦你?)?(?:帮我|给我|替我)?)"
_START = rf"(?:(?:现在|从现在起|接下来|以后)?先?{_POLITE}(?:现在|先)?只?(?:把|将)?)"
_HALT = r"(?:暂停|停一下|停下|停掉|停止|关掉|关闭|静音|停|关)"
_OPEN = r"(?:恢复|开启|打开|开回来|开回去)"
_TARGET = rf"{_SCOPE}{_TOPIC}"
_END = r"(?:一下|吧|一下吧)?"
_OFF = re.compile(
    rf"{_START}(?:{_TARGET}{_ALL}先?{_HALT}|{_HALT}{_TARGET}|"
    rf"{_SCOPE}{_MAIL}{_ALL}就?先?(?:不要|别再?|不用|暂不|先不)(?:给我|再)?(?:提醒|通知|推送)我?了?|"
    rf"(?:不要|别再?|不用|先不)(?:再)?(?:给我)?(?:弹出?|推送){_SCOPE}{_MAIL}了?|"
    rf"{_SCOPE}{_MAIL}(?:来|到|来了|到了)的?时候就?先?(?:别|不用|不要)(?:叫|通知|提醒|打扰)我了?|"
    rf"{_SCOPE}{_MAIL}{_ALL}先?(?:静音|暂停|免打扰)){_END}"
)
_ON = re.compile(
    rf"(?:{_START}|(?:就|光)把)(?:{_TARGET}{_ALL}(?:现在|立刻|马上)?(?:给我|帮我)?"
    rf"(?:重新|再|照常)?{_OPEN}|(?:重新)?{_OPEN}{_TARGET}|"
    rf"{_SCOPE}{_MAIL}{_ALL}(?:照常|照旧|正常|重新|继续)(?:提醒|通知)我?|"
    rf"(?:每封|每一封|所有)新?{_MAIL}{_ALL}(?:提醒|通知)我|一直开着{_TARGET})(?:吧|一下|一下吧|就好)?"
)
# A standing instruction triggered only by new mail. No free condition,
# arbitrary sender, unread filtering, message content, or time range.
_FUTURE = r"(?:从现在起|从现在开始|接下来|今后|以后|往后)?"
_USUAL = r"(?:照常|照旧|正常|继续|重新)?"
_REPLY = rf"(?:都|就)?{_USUAL}(?:提醒|通知)我"
_INCOMING = rf"(?:(?:有|收到|每当收到|只要有){_SCOPE}{_MAIL}|{_SCOPE}{_MAIL}(?:来|到|来了|到了))"
_SUBSCRIBE = re.compile(
    rf"{_FUTURE}{_POLITE}(?:{_INCOMING}{_REPLY}|{_REPLY}收{_SCOPE}{_MAIL})(?:吧|就好)?"
)
_STAY = re.compile(rf"(?:{_WAIT}|(?:等|直到)?我(?:自己|手动|亲自)(?:来|再)?(?:开|恢复)|"
                   r"等我(?:再)?(?:说|通知)(?:开|恢复)?再(?:开|恢复)|等我(?:再)?通知)")
_UNTIL = re.compile(rf"{_SPAN}$")
# "Leave the other channels alone" has its own object and predicate.
# Resolve it independently of the position or polarity of the main command.
_REST = r"(?:其[他它]|其余|别的|[余剩]下)(?:的)?(?:事|消息|来源|提醒|通知|推送|设置|渠道)?"
_SAME = r"(?:不变|原样|照常|照旧)"
_KEEP_ACTIVE = re.compile(r"保持(?:其[他它]|其余|别的)的?(?:渠道|提醒|通知|推送|消息来源)")
_KEEP = re.compile(
    rf"(?:{_REST}(?:(?:保持)?{_SAME}|(?:别|不|不用|不要)(?:改|动)|还得听|有动静照常说)"
    rf"|(?:别动|别改|不要动|不要改|不影响){_REST}|保持{_REST}{_SAME}"
    # A named configuration can be preserved directly. Other *notifications*
    # may mean a new subscription, so still require an explicit unchanged state.
    rf"|保持(?:其[他它]|其余|别的)的?(?:设置|偏好|规则))"
)
# A predicate about *current availability* cannot set a duration on its own.
# Require the present predicate as a whole. Never discard free text, a future
# condition, a third-person speaker or a quotation to obtain a command.
_PRESENT = r"(?:现在|此刻|这会儿|眼下|目前|今天)"
_SELF = r"我(?:这边|手头)?"
# Use the same subject and present-time order in both directions. The
# change-of-state particle matters: isolated "方便" can start a question.
_AVAILABLE = re.compile(
    rf"(?:{_SELF}(?:{_PRESENT})?|{_PRESENT}{_SELF})(?:已经|又|终于)?"
    rf"(?:(?:有(?:时间|空)|(?:空|闲)(?:下来|出来)|方便)"
    rf"|(?:已?能|可以|方便)(?:收|接收|看)(?:{_MAIL}|消息|提醒|通知))(?:了|啦)"
)
_OCCUPIED = re.compile(
    rf"(?:(?:{_PRESENT})?(?:我(?:这边)?)?|我{_PRESENT})(?:(?:正?在|正)忙(?:着)?|忙着|没空)(?:呢)?"
)
# A reason for the instruction must be a current activity, not a quotation,
# conditional, different account, referenced instruction, or implicit expiry.
_TASK_ACTION = r"(?:录制?|拍摄?|编写|整理|清点|绘制|制作|校对|盘点|缝制|印刷|描|画|装|缝|踩)"
# Do not strip an arbitrary "reason" before a command. In particular "while I
# do X", third-party speech, and an end condition must not become an indefinite mute.
_JOB = (r"(?:样张|校样|样品|作品|稿件|海报|底片|花纹|图案|花|画|图纸|布料|衣服|证件|票据|"
        r"材料|文件|表格|报告|方案|资料|课程|产品|机器|设备|声音|音频|音乐|配音|视频|照片|节目)")
_PIECE = rf"(?:[一两二三四五六七八九十几][份件张条段批套首组台场页])?{_JOB}"
_CURRENT_WORK = re.compile(
    rf"(?:我(?:正(?:在)?|现在|准备|在)(?:给[\u4e00-\u9fff]{{1,3}}(?:底|面|边|壁|口))?"
    rf"|(?:今天|我现在|现在|这会儿|我)?在[\u4e00-\u9fff]{{1,4}}(?:间|室|馆|房|厂|店|车间|现场))"
    rf"{_TASK_ACTION}{_PIECE}呢?"
)
_FINISHED_WORK = re.compile(
    rf"(?:我)?(?:已经|刚刚|刚)?(?:{_PIECE})?{_TASK_ACTION}(?:好|完)(?:了|啦)"
    r"|(?:我)?(?:机器|设备|投影|相机|电脑|录音机|打印机|麦克风|摄像机)(?:已经)?(?:关|关好|关掉)(?:了|啦)"
)
_OTHER_SPEECH = re.compile(
    r"时候|之前|之后|期间|昨天|明天|转告|要求|转述|转达|引用|翻译|规则|模板|测试|试试|每天"
    r"|谁|他说|如果|条件|等到|倘|假|要是|除非|计划|是否|一旦|可能|的话|直到|邮件|信箱|邮箱|设置|账号"
)
_TIMED = re.compile(rf"(?:接下来|未来|先)?{_SPAN}")
_FINISHED = re.compile(rf"(?:{_NOW_FREE}|{_COMPLETE.pattern}|(?:会|会议|活动)(?:已经)?散了|"
                       r"(?:我|孩子|宝宝|小朋友)(?:已经)?(?:醒|睡醒|起来)了|"
                       r"(?:我)?(?:笔记|稿子|记录|报告|作业|谱子|表格|代码|文件|文章|材料|文档)"
                       r"(?:刚刚|已经|刚)?(?:写|读|记|核对|整理|改|交|看|处理)完了)")
_ASK = re.compile(r"吗|么|没有|怎么样|怎么设|什么状态|什么样|什么设置|什么范围|哪[个一]?档|"
                  r"是否|开着没|停着没|关着没|开了没|还在|查一下|查询|查看|核对|看一下|还.{0,4}吧[？?]|[?？]$")
_OFF_CONTEXT = re.compile(r"(?:马上|就要|正在)(?:开会|上课|开始|直播|录音|发言|工作)(?:了)?")
_MARKER = re.compile(_TOPIC)
_TASK = re.compile(
    rf"我(?:现在|这会儿)?(?:正在|在|要|得|需要)?(?:专心|集中精力|开始)?(?:{_ACTIVITY}|赶稿|记谱|"
    r"做饭|午休|休假|备课|写代码|学习|处理工作|睡觉|赶路|开车|"
    r"(?:哄|陪)(?:宝宝|孩子|小孩|小朋友)(?:午睡|休息|睡觉|学习))了?"
)


def _context(first):
    # Only complete, current activities. Free form reasons can quote someone
    # else's instruction, describe the future, or impose an unhandled end time.
    return (_OCCUPIED.fullmatch(first) or re.fullmatch(_NOW_BUSY, first)
            or _OFF_CONTEXT.fullmatch(first) or _TASK.fullmatch(first)
            or (not _OTHER_SPEECH.search(first) and _CURRENT_WORK.fullmatch(first)))


# A completed event needs a nominal subject. A short subject can qualify
# an activity class (e.g. a class, shift or meeting), never another clause.
# A two-part compound is admissible only when the whole clause ends with
# an aspect-marked completion and carries no attribution, condition or date.
_STEM = r"[\u3400-\u9fff]{2}"
_EVENT = r"(?:活动|任务|环节|会议|课程|训练|练习|工作|比赛|班|课|会|赛)"
_COMPLETION = re.compile(
    rf"(?:(?P<stem>{_STEM})(?:{_EVENT})?|(?P<compound>{_STEM}{_STEM})|(?:{_ACTIVITY}|{_TASK_ACTION}){_EVENT})"
    r"(?:(?P<aspect>已经|刚刚|刚|现已)结束[了啦]?|结束[了啦])"
)
_NON_NOMINAL = re.compile(
    r"[说讲话问传称嘱帮让叫仿写念他她你您我咱它不未没无别否等待若要能想该即当如假将或以仍才就快]"
    r"|命令|告诉|一旦|万一|预[计告]|宣布|盼着|希望|代述|听见|听到|看到|以为|提到|"
    r"通知|提醒|暂停|恢复|推送|授权|指令|口令|消息|权限|[上下本][次周月]|[早晚今明隔][天早晚日年]"
    r"|周[一二三四五六日天末]|[昨今明前后][日天早晚]|[每到在]|曾经|示例|举例|例句"
    r"|确认|确定|核实|证实|查明|求证|知道|了解|推[测断]|听[闻信]|据[悉传]"
    r"|[的请拟但除虽到后再须才刚有过已]|表示|需要|询问|提议|建议|承诺|告知|声明|可能|即将"
    r"|[何哪怎几]|[似几]乎|仿佛|听来|看似|好像|好比|应该|也许|大概|疑似|预计|预定|盼望|临近"
)


def _finished(first):
    if _AVAILABLE.fullmatch(first) or _FINISHED.fullmatch(first):
        return True
    if _OTHER_SPEECH.search(first):
        return False
    if _FINISHED_WORK.fullmatch(first):
        return True
    done = _COMPLETION.fullmatch(first)
    if not done or _NON_NOMINAL.search(done["stem"] or done["compound"] or ""):
        return False
    # An unrecognised four-character span can be a second clause rather
    # than an activity. Do not take a bare "结束了" as evidence here.
    return not done["compound"] or bool(done["aspect"])


@dataclass(frozen=True)
class MailPlan:
    """One source operation and a precondition on the untouched scope.

    'Keep the other alerts' can mean 'leave them alone' OR 'keep them on'.
    These readings agree only if that coverage is already in force.
    """
    setting: MailSetting
    requires_coverage: bool = False
    # Releasing an earlier hold is a conditional transition. It cannot
    # grant permission, reconfigure another source or reopen a global mute.
    release: bool = False


def _preservation(text):
    if _KEEP.fullmatch(text):
        return "unchanged"
    if _KEEP_ACTIVE.fullmatch(text):
        return "covered"
    return None


_TOPIC_ALONE = re.compile(rf"{_TARGET}")
_VERB_ALONE = re.compile(rf"(?P<action>{_POLITE}(?:重新)?(?:{_OPEN}|{_HALT})){_END}")


@dataclass(frozen=True)
class _Frame:
    """Every clause is consumed exactly once, or the whole request fails."""
    context: str | None
    keep: str | None
    operation: tuple[str, ...]


def _frame(clauses):
    context = keep = None
    operation = []
    for i, clause in enumerate(clauses):
        preserved = _preservation(clause)
        if preserved:
            # Never split a verb from its object or detach a qualification.
            if keep or (operation and i + 1 < len(clauses)):
                return None
            keep = preserved
            continue
        stance = None
        if clause in ("从现在起", "现在", "从现在开始"):
            stance = "now"
        elif _context(clause):
            stance = "busy"
        elif _finished(clause):
            stance = "done"
        if stance:
            if operation or context:
                return None
            context = stance
        else:
            operation.append(clause)
    if not operation:
        return None
    # A standalone topic may precede an explicit action, but neither part
    # can qualify the other with an extra condition, source or time.
    if (len(operation) == 2 and _TOPIC_ALONE.fullmatch(operation[0])
            and (verb := _VERB_ALONE.fullmatch(operation[1]))):
        operation = [verb["action"] + operation[0]]
    return _Frame(context, keep, tuple(operation))


# A separate delivery preference. It never unmutes a channel, creates a
# subscription or changes the host's permission to see any document.
_DIRECT_TOPIC = rf"(?:直接发给我|直送给我|直送)的?{_MAIL}"
_DUTY = r"(?:还|仍|仍然)?(?:需要|要|等|等着|得)我(?:来)?(?:处理|跟进|回复|确认)"
_REPORTS = r"(?:已经?|都已)(?:办[好完结]|处理[好完]|完成|解决)的?"
_FILTER = re.compile(
    rf"{_POLITE}(?:"
    rf"(?:{_DIRECT_TOPIC}[，, ]*)?只(?:给我)?(?:提醒我?|通知我?){_DUTY}的(?:{_DIRECT_TOPIC}|{_MAIL})|"
    rf"{_DIRECT_TOPIC}[，, ]*只(?:给我)?(?:提醒我?|通知我?){_DUTY}的|"
    rf"{_REPORTS}{_MAIL}(?:就|先)?(?:不要|不用|别)(?:再)?(?:提醒|通知|打扰)我?了?)"
)
_EVERY = re.compile(rf"{_POLITE}(?:所有|每封|每一封)?{_DIRECT_TOPIC}(?:全部|都)(?:提醒|通知)我")
_READ_FILTER = re.compile(rf"(?:查看{_MAIL}筛选|(?:现在)?{_DIRECT_TOPIC}(?:现在)?怎么提醒我?)[？?]?")


def delivery_choice(text):
    """A complete turn required. Qualification, duration and quoting abstain."""
    if not text or len(text) > 96 or not text.isprintable():
        return None
    line = text.strip().rstrip("。!！")
    if _FILTER.fullmatch(line):
        return "focus"
    if _EVERY.fullmatch(line):
        return "all"
    if _READ_FILTER.fullmatch(line):
        return "show"
    return None


_NOW_ALLOWED = r"(?:现在|这会儿|从现在起)?可以"
_BACK = rf"(?:重新|再)?{_OPEN}"
# Marked permission to return to the previous mode. Consume the entire
# source and action in either order, including the final change marker.
# A report about an accomplished change and a question both abstain.
_RELEASE = re.compile(
    rf"(?:{_TARGET}{_ALL}{_NOW_ALLOWED}{_POLITE}{_BACK}|"
    rf"{_NOW_ALLOWED}{_POLITE}(?:把|将){_TARGET}{_ALL}{_BACK}|"
    rf"{_NOW_ALLOWED}{_POLITE}{_BACK}{_TARGET})了"
)


def mail_plan(text):
    """Compile the whole utterance. No changes, user authority or state here."""
    if len(text) > 120 or not re.search(_MAIL, text) or not text.isprintable():
        return None
    clauses = re.split(r" *[，,。；;] *", text.strip().rstrip("。！!"))
    if not 1 <= len(clauses) <= 4 or not all(clauses):
        return None
    if any(ch in text for ch in "“”「」‘’'\"：:？?"):
        return None

    parsed = _frame(clauses)
    if not parsed:
        return None
    context, keep = parsed.context, parsed.keep
    clauses = list(parsed.operation)

    body = clauses[0]
    timed = _TIMED.match(body)
    duration = None
    if timed:
        duration = millis(timed[1], timed[2])
        if not duration:
            return None
        body = body[timed.end():].strip()
        if body:
            clauses[0] = body
        else:
            clauses.pop(0)
    elif trailing := _UNTIL.search(body):
        duration = millis(trailing[1], trailing[2])
        if not duration:
            return None
        clauses[0] = body[:trailing.start()].strip()
    if not clauses or len(clauses) > 2:
        return None
    command = clauses[0]
    rest = clauses[1] if len(clauses) == 2 else ""
    if (not duration and context != "busy"
            and (not rest or _TOPIC_ALONE.fullmatch(command))
            and _RELEASE.fullmatch(command + rest)):
        return MailPlan(MailSetting(False), keep == "covered", release=True)
    # A first-person statement of intent must still contain a complete,
    # affirmative instruction. No condition, quotation or extra operation.
    command = command.removeprefix("我想")
    if _OFF.fullmatch(command) and context != "done":
        if (not rest or (duration and re.fullmatch(_RETURN, rest))
                or (not duration and _STAY.fullmatch(rest))):
            return MailPlan(MailSetting(True, duration), keep == "covered")
        return None
    if duration or rest or context == "busy":
        return None
    # 只开邮件 can also mean "turn everything else off". The complement
    # disambiguates only when it explicitly preserves the remaining scope.
    switch = _ON.fullmatch(command)
    if switch and "只" in command and keep != "unchanged":
        return None
    if (re.search(r"(?:打开|看)我的?(?:邮件|来信)通知", command)
            or re.fullmatch(rf"{_POLITE}打开{_MAIL}通知", command)):
        return None
    if switch or _SUBSCRIBE.fullmatch(command):
        return MailPlan(MailSetting(False), keep == "covered")
    return None


def mail_setting(text):
    """Unconditional commands only. A stateful port must resolve the whole plan."""
    plan = mail_plan(text)
    return plan.setting if plan and not (plan.requires_coverage or plan.release) else None


_WHICH = re.compile(
    r"(?:哪些|哪种|哪类|哪几|都有什么|还有什么|哪一种).{0,15}(?:提示|消息|通知|提醒|开着|关着)"
    r"|(?:还|现在|刚才|目前|落下|这会儿).{0,18}(?:还有哪些|哪种|哪类|没开|关着|开着|设好|安静着)"
)
_TOGGLE_WORD = re.compile(r"提醒|通知|消息|邮箱|来信|邮件|信箱")


def scope_question(text):
    """An inspection cannot turn any source on, grant a read or select a message."""
    if len(text) > 110 or not _TOGGLE_WORD.search(text):
        return False
    if re.search(r"转告|转述|复述|他说|她说|翻译|润色|改写|标题|原文|内容|密码|正文|写一|假如|如果|引用|“|「",text):
        return False
    return bool(_WHICH.search(text) and re.search(
        r"开着|关着|设好|安静|停着|没开|会提醒|关的是|提醒我|暂停",text))


def settings_intent(text):
    """Only describe policy. No attempt here can select a letter or execute a command."""
    if len(text)>200 or not (_MARKER.search(text) or
                              (re.search(_MAIL,text) and re.search("提醒|推送|静音|通知我",text))):
        return None
    if re.search(r"润色|翻译|造句|改写|写一|起草|草拟|标题|例句|原文|正文|转述|他说|她说|“|「",text):
        return None
    indirect = re.search(
        r"如果|要是|假如|比如|能否|可以|能不能|会不会|为什么|如何|怎么开|怎么关|"
        r"要不要|行不行|好不好|是不是要|可否|请.*(?:开|停)|要[开关停]", text)
    if _ASK.search(text) and not indirect:
        return "settings_mail_state"
    return "settings_mail_help"


def mail_guidance(text):
    """Prompt for a fresh complete request, never an implicit yes/no grant."""
    # A recognized operation inside free text is useful for clarification
    # only. The next turn must still be a complete fresh instruction.
    parts = re.split(r" *[，,。；;] *", text.strip().rstrip("。！!"))
    if len(parts) > 1 and any("结束" in c for c in parts):
        commands = [mail_plan(c) for c in parts]
        if len(parts) >= 3 and not any(commands):
            commands.append(mail_plan("，".join(parts[-2:])))
        targets = [c for c in commands if c is not None]
        if len(targets) == 1 and not targets[0].setting.pause:
            return ("要现在恢复来信提醒吗？我不能替你确定前提是否成立。"
                    "如需立即生效，请单独说“恢复邮件提醒”。")
    if re.search(r"暂时|暂且|一会|一阵|等会|过会|稍后|待会|有空|时候|之后|等我|回头|过后|再说", text):
        return ("需要从现在起暂停多久，还是现在恢复？我不能按未知时间自动切换。"
                "可说“接下来5分钟暂停邮件提醒”或“恢复邮件提醒”。")
    if re.search(r"只|仅|保持|其他|其它|别的|其余", text):
        return ("其他设置要保持原样吗？请说“只暂停邮件提醒，其他设置不变”"
                "或“只恢复邮件提醒，其他设置不变”。")
    return "要现在暂停还是恢复？可单独说“暂停邮件提醒”或“恢复邮件提醒”。"
