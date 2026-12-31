"""Conservative, optional treatment of explicitly informational direct mail.

Decisions affect interrupts only. A user can still inspect the current document.
Never infer a standing preference, a source identity, or a real person's role.
"""
import re

from .report_state import report_only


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
_ACCOUNTED = re.compile(r"(?:已|已经).{0,16}(?:完毕|完成|办妥|结束|结清|签收|办结|处理好|妥当|搞定)")
_NO_REPLY = re.compile(r"(?:无须|无需|不需要|不用)(?:你|您)?(?:再)?(?:回复|答复|回信|确认)")
_SAME = re.compile(r"(?:执行人|责任人|经办人|负责人|分工|人员|由谁处理)(?:仍然?|保持)?(?:不变|照旧)|(?:仍由|还是)原(?:经办人|负责人|执行人)")
_RETAIN = re.compile(r"(?:^|[，,。 ])(?:请)?(?:仍|继续|依旧)?按(?:照)?原(?:有)?(?:分工|职责)"
                     r"(?:检查|核对|执行|处理|跟进|办理|进行|操作|落实)?[。！! ]*$")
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


def intent(text, previous=None):
    """Decide only on explicit evidence. A correction may preserve an explicit CC."""
    text = text.removeprefix("@我 ").strip()
    if _REPORT.search(text):
        return "possible_action"
    # The closing instruction may explicitly preserve every earlier role.
    # Do not let that override a new personal action elsewhere in the message.
    if previous == "cc" and (keep := _RETAIN.search(text)):
        prefix = text[:keep.start()]
        if not _ACTION.search(prefix) and not re.search(r"你|您|改派|另行|换人|[?？]", prefix):
            return "cc"
    if _ACTION.search(text):
        return "possible_action"
    if report_only(text):
        return "done"
    if _RETRACT.match(text) and not _CHANGE.search(text):
        return "cancel"
    if _outstanding(text):
        return "possible_action"
    if _CC.search(text) or re.fullmatch(r"[^，,。；;]+(?:仅|只)供(?:参考|知悉|知会|备案|留档)[。！!]?", text):
        return "cc"
    if previous == "cc" and _SAME.search(text) and not re.search(
        r"你|您|本人|另行|交接给|改派|改由|分配|转交|移交|换人", text
    ):
        return "cc"
    if _NO_WORK.search(text) or _EXCUSED.search(text) or (_ACCOUNTED.search(text) and _NO_REPLY.search(text)):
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
