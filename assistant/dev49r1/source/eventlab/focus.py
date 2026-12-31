"""Conservative, optional treatment of explicitly informational direct mail.

Decisions affect interrupts only. A user can still inspect the current document.
Never infer a standing preference, a source identity, or a real person's role.
"""
import re

from .report_state import needs_attention, report_only


# A pending personal action wins over a closing phrase, including "no reply".
_ACTION = re.compile(
    r"(?:(?<!申)请(?!忽略|知悉|悉知|周知|知晓|留存|假)|麻烦|拜托|能否|可否|能不能|"
    r"(?:你|您|本人)(?:也|再|仍(?!仅|只)|还|另外|接着|现在|随后|先|负责|来|跟进|务必|必须|要|需要|得|须|把|将|记得)|"
    r"(?:派给|分给|转交|交由|移交给|交给|改由|归|轮到)(?:你|您|本人)|"
    r"仍需|还需|务必|必须|别忘|记得|轮到你|等你|待你|需要你|由你|交给你|改为你|"
    r"但(?:是)?|不过|另外|同时|除此|除非|如果|假如|[?？])")
_REPORT = re.compile(r"[「」『』“”\"‘’]|转述|转发|据说|有人说|原文|不要撤回|未撤回|没有撤回|不取消|未取消|"
                     r"并非|不是|不再仅|不只是|并不|不代表|不等于|并未|绝非|别以为|并没有")
_CC = re.compile(r"(?:你|您)(?:依旧|仍然?)?(?:只是|仅为|仅作|只是被|只作|只需|仅需|只|仅)(?:抄送|知悉|知会|备案|留档|了解)"
                 r"|(?:^|[，,。；; ])(?:仅|只)(?:供你|供您|供|向你|给你|作)?(?:抄送|知悉|知会|参考|备案|留档)")
_NO_WORK = re.compile(r"(?:你|您)?(?:无须|无需|不需要|不用)(?:你|您)?(?:再|做任何|额外|参与)?(?:处理|操作|跟进|行动|做任何事|做什么|做任何操作|办理)")
_NO_REPLY = re.compile(r"(?:无须|无需|不需要|不用)(?:你|您)?(?:再)?(?:回复|答复|回信|确认)")
_SAME = re.compile(r"(?:执行人|责任人|经办人|负责人|分工|人员|由谁处理)(?:仍然?|保持)?(?:不变|照旧)|(?:仍由|还是)原(?:经办人|负责人|执行人)")
_RETAIN = re.compile(r"(?:请)?(?:仍|继续|依旧)?按(?:照)?原(?:有)?(?:分工|职责)"
                     r"(?:检查|核对|执行|处理|跟进|办理|进行|操作|落实)?")
_EXCUSED = re.compile(r"(?:全权|独立)(?:处理|负责|完成|办理)[，,。 ]+"
                      r"(?:你|您)(?:不用|不必|无需|无须|不需要)(?:再)?(?:参与|参加|到场)[。！! ]*$")
_RETRACT = re.compile(r"^(?:通知[，,:： ]*)?(?:现已|已经|已|现在)?(?:撤回|取消)(?:[上前原这此该刚了今本一项封条个次]|[。！!，, ]|$)")
_CHANGE = re.compile(r"改(?:成|为|由|到|交|送|发|派)|另行|换成|重新|照常|仍然|继续|改期|恢复|更正|新安排|仍要|依旧")


def _outstanding(text):
    """Scope each release to its own object. An unaccounted recipient wins.

    A negative statement about one object is not a blanket exemption.
    Replacing the exact spans also prevents a subject from disappearing
    just because the same person has two different roles in the message.
    """
    remaining = text
    for exempt in (_EXCUSED, _NO_WORK, _NO_REPLY, _CC):
        remaining = exempt.sub(" ", remaining)
    return bool(re.search(r"你|您|本人|另有|还需|还差|仍需|需要|等待|缺少|尚待|未完", remaining))


# A full personal exemption says nothing about a second predicate. Accept
# only a separate retrospective or a short completed check / change of custody.
# Checking that a fact holds differs from finishing a delegated task.
_CHECK = re.compile(r"(?:(?:核实|确认)(?:过|好|完毕|完)?|(?:核对|检查)过?)[了啦]?(?=[，,。；;！! ]|$)")
_CLOSED = re.compile(
    r"已经?(?:核对|检查|核实|登记|归档)|[\u4e00-\u9fff]{1,3}已经?(?:归还|由[\u4e00-\u9fff]{1,3}接手)")


def _only_release(text):
    if len(text) > 256 or not text.isprintable():
        return False
    parts = [s.strip() for s in re.split(r"[，,。；;！!]+", text.rstrip("。！!"))]
    return (len(parts) <= 6 and any(_NO_WORK.fullmatch(p) for p in parts)
            and all(_NO_WORK.fullmatch(p) or _NO_REPLY.fullmatch(p)
                    or _CLOSED.fullmatch(p) or report_only(p) and not _CHECK.search(p)
                    for p in parts))


# Identify who owns each clause independently. No permission, address or
# previous role is inferred from a named worker in the body.
_LABEL = r"[\u4e00-\u9fffA-Za-z0-9_-]"
_OBJECT = _LABEL + r"{1,16}?"
_OTHER = _LABEL + r"{1,5}"
_ALLOCATION = re.compile(
    rf"{_OBJECT}(?:改派给|指派给|分派给){_OTHER}"
    rf"|{_OBJECT}(?:改由|仍由|由|归){_OTHER}(?:负责|经办|办理|接手|处理)"
    rf"|{_OTHER}负责{_OBJECT}")
# A bare transfer verb with an object can be an instruction to the reader.
# Limit this to an assignment statement. Leave hand-offs visible.
# A lead-in can qualify the next assignment, but cannot excuse a standalone
# instruction. Unknown predicates, people and questions keep their alert.
_LEAD = re.compile(rf"{_LABEL}{{1,8}}(?:之)?(?:前|后)")
_UNCERTAIN = re.compile(
    r"你|您|本人|自己|各位|大家|我们|请|快|马上|务必|先|赶|通知|提醒|把|将|去|让|叫|安排|催|转告|"
    r"需|待|[未不没别勿拟应须若或]|打算|预计|有变|急|尚|可能|暂时|改回|取消|撤回|是否|谁|怎么|"
    r"负责.+负责|负责.+(?:给|由|归)|(?:给|由|归).+(?:给|由|归)")
_INFO_ROLE = re.compile(rf"(?:{_OBJECT})?(?P<copy>{_CC.pattern})")
_EXISTING = re.compile(rf"(?P<subject>{_OBJECT})??(?:{_SAME.pattern}|{_RETAIN.pattern})")
# The rest of the sentence must independently account for a revision.
# An explicit third-party subject is stronger than an unnamed imperative.
_BY_OTHER = re.compile(rf"(?:{_LEAD.pattern})?由{_LABEL}{{3,32}}")
_FACT = re.compile(rf"{_LABEL}{{1,8}}(?:改动|变更|(?:[改换]|调整)(?:为|到|成) *{_LABEL}{{1,12}})")


def _preserved(part):
    match = _EXISTING.fullmatch(part)
    return bool(match and not _UNCERTAIN.search(match["subject"] or ""))


def _entire_copy(text, previous):
    """Every clause must have a visible subject or be informational.

    A prior role applies only to explicit continuity on this source item.
    An instruction to assign work is itself work for the recipient.
    """
    if len(text) > 256 or not text.isprintable():
        return False
    parts = [s.strip() for s in re.split(r"[，,。；;！!]+", text.rstrip("。！!"))]
    if not 1 <= len(parts) <= 6:
        return False
    copy = lead = kept = False
    for part in parts:
        if not part:
            return False
        if not _UNCERTAIN.search(part):
            if _ALLOCATION.fullmatch(part) or _BY_OTHER.fullmatch(part):
                lead = False
                continue
            if not lead and _LEAD.fullmatch(part):
                lead = True
                continue
        if lead:
            return False
        if _NO_REPLY.fullmatch(part) or _NO_WORK.fullmatch(part):
            continue
        if _CC.fullmatch(part):
            copy = True
            continue
        role = _INFO_ROLE.fullmatch(part)
        if role and not _UNCERTAIN.search(part[:role.start("copy")]):
            copy = True
            continue
        if previous == "cc":
            if _preserved(part):
                kept = True
                continue
            if _FACT.fullmatch(part) and not _UNCERTAIN.search(part):
                continue
        if report_only(part) and not _CHECK.search(part):
            continue
        return False
    return (copy or kept) and not lead


def intent(text, previous=None):
    """Decide only on explicit evidence. A correction may preserve an explicit CC."""
    text = text.removeprefix("@我 ").strip()
    if _REPORT.search(text) or needs_attention(text):
        return "possible_action"
    if (previous == "cc" and (_SAME.search(text) or _RETAIN.search(text))
            and _entire_copy(text, previous)):
        return "cc"
    # Check the subject of a completed action before matching a broad verb
    # in the original request. A mixed or unresolved report falls through.
    if report_only(text):
        # Evidence that something was checked is not evidence that the
        # underlying condition was resolved. Keep the uncertain case visible.
        if _CHECK.search(text):
            return "possible_action"
        return "done"
    if _ACTION.search(text):
        return "possible_action"
    if _RETRACT.match(text) and not _CHANGE.search(text):
        return "cancel"
    if _outstanding(text):
        return "possible_action"
    if _CC.search(text):
        return "cc" if _entire_copy(text, previous) else "possible_action"
    if re.fullmatch(r"[^，,。；;！!]+(?:仅|只)供(?:参考|知悉|知会|备案|留档)[。！!]?", text):
        return "cc"
    if _NO_WORK.search(text):
        return "done" if _only_release(text) else "possible_action"
    if excused := _EXCUSED.search(text):
        # Account for the whole handover, not only its last two words.
        if re.fullmatch(r"(?:(?:申请)?(?:交|转)?由)?[\u4e00-\u9fff]{1,3}", text[:excused.start()]):
            return "done"
    return "possible_action"


class MailAttention:
    """At most one current role and one outstanding print per source-local key."""
    def __init__(self, *, enabled=True):
        self.enabled = enabled
        self.roles = {}
        self.notified = set()
        self.copies = set()

    def observe(self, event, *, active=False):
        """Record the accepted revision, even if it has no alert card.

        A role describes this revision, not what the person has been told.
        Store no body and never use the text of an ordinary copy as a role.
        """
        previous = self.roles.get(event.key)
        context = "cc" if event.key in self.copies else None
        role = ("copy" if event.copy_only else "assigned" if event.assigned else
                "alert" if event.alert_only else
                intent(event.value, context) if event.addressed else "ordinary")
        if role == "cc" and active:
            self.copies.add(event.key)
        else:
            self.copies.discard(event.key)
        self.roles[event.key] = role
        return previous, role

    def mute(self):
        # An implied role in the next instruction cannot bridge a mute.
        # Keep explicit classifications for originals the person can request.
        self.copies.clear()

    def disputed(self, key):
        self.copies.discard(key)
        self.roles[key] = "disputed"

    def can_skip(self, event):
        """A new preference cannot hide a correction to an earlier delivery."""
        return (event.addressed and event.key not in self.notified
                and self.roles.get(event.key) in ("cc", "done"))

    def quiet(self, event):
        key = event.key
        previous, role = self.observe(event, active=True)
        # If this program never saw the predecessor, the user might have learned
        # it elsewhere. If a prior instruction was printed, its correction matters.
        if self.enabled and role == "cancel":
            return previous is not None and key not in self.notified
        if self.enabled and self.can_skip(event):
            return True
        return False

    def written(self, key):
        if self.roles.get(key) in ("cc", "done", "cancel"):
            self.notified.discard(key)
        else:
            self.notified.add(key)

    def forget(self, key):
        # A successful invalidation settles this receipt. Keep only the
        # distinction between a known item and a first-ever retraction.
        self.roles[key] = "invalidated"
        self.copies.discard(key)
        self.notified.discard(key)
