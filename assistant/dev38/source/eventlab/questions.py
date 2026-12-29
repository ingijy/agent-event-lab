"""Explicit revisions of ordinary questions within one authenticated input stream.

An edit can retire an ordinary question. It cannot change a notification
setting, transfer mail access, or recover conversation text for a provider.
"""
from dataclasses import dataclass
import re
from threading import Event

from .dialogue import UserTurn

# Dedicated commands are also the disambiguation path for a host widget.
HELD_PAGE = re.compile(r"查看暂存提问(?: +([0-9]{1,16}))?")
_NUMBER = r"[1-9][0-9]{0,15}"
_CANCEL = re.compile(rf"/撤 +({_NUMBER})")
# Only accept a complete displayed label. An ordinal like "第二个问题"
# need not equal an input sequence: controls also advance that number.
_LABEL = re.compile(rf"提问 *({_NUMBER})")
_CONFIRM = re.compile(rf"确认 *提问 *({_NUMBER})[。！!]?")
_UNRESOLVED = re.compile(r"(?:[\w -]+)?(?:题|问|请求|计算|提问 *[0-9]+)")
_REVISE = re.compile(rf"/改 +({_NUMBER}) +(.+)")
_PREVIOUS = r"(?:上(?:一?[个条道次]?(?:问|题|问题|提问)|次的(?:提问|问题))|刚才(?:那[个条道])?的?(?:题|问题|提问))"
_NAMED = re.compile(
    r"(?:刚才|之前|前面|上次)(?:的)?(?:关于)?(?P<name>[a-zA-Z0-9_\-\u3400-\u9fff]{2,32}?)"
    r"的(?:计算|问题|提问|请求)"
)
_POLITE = r"(?:请|麻烦)?(?:你)?(?:帮我|替我)?"
# A reference may name a task type. Match the type against the earlier
# request, not against generated text or the last message on a different port.
_RELATIVE = re.compile(
    r"(?:上次|刚才|之前|前面|上)(?:的?(?:那|这)?一?(?:个|条|道|次|句))?的?"
    r"(?P<kind>提问|问题|请求|计算|题|问|答案)"
)
_PIN = re.compile(rf"暂存提问 +({_NUMBER})[。！!]?")
_KEEP = re.compile(rf"保留提问 +({_NUMBER})[。！!]?")
_NO_REPLY = r"(?:不用|不必|不要)(?:再)?(?:回答|答)"
# Both orders use the same withdrawal act and the same, fully matched target.
_WITHDRAW = r"(?:取消|撤回|撤销|作废|撤掉)"
_PREFIX = re.compile(rf"{_POLITE}(?P<action>{_WITHDRAW}|{_NO_REPLY}|更正|修改|替换)(?P<what>.+?)了?")
_SUFFIX = re.compile(
    rf"{_POLITE}(?:把|将)?(?P<what>.+?)"
    rf"(?P<action>不算了?|{_WITHDRAW}了?|{_NO_REPLY}了?|改为|改成|换成|更换为)(?:这样|这个|如下)?"
)
# A bare "stop doing X" is not authority. The second clause must independently
# identify a question AND withdraw it, without a condition or change of mind.
_STOP_ACTIVITY = re.compile(r"(?:不用|不必|不要)(?:再)?(?P<verb>[\u3400-\u9fff]{1,5})了")
_WEAK = re.compile(r"(?:刚才|前面|之前)(?:的|那[一]?[个条道句])")
# A local, exact span edit. Never attach an arbitrary previous prompt to a new chat.
_SPAN = re.compile(
    rf"{_POLITE}(?:把|将)?(?P<target>{_PREVIOUS}|提问 *{_NUMBER}) *(?:里|中)?的? *"
    r"「(?P<old>[^「」]{1,256})」(?:改为|改成|换成|换为|替换为)「(?P<new>[^「」]{1,256})」"
)
_PREV = re.compile(_PREVIOUS)
# A cancellation followed by more text is not necessarily an instruction.
# Require an independent replacement act. A trailing question, qualification
# or self-correction of the cancellation itself needs an explicit target.
_QUALIFIER = re.compile(
    r"^(?:如果|假如|要是|只要|一旦|等到|除非|是否|可以吗|行吗|好吗|能否|对吗)"
    r"|^(?:这|那|刚才|此话|上面).{0,12}(?:意思|含义|怎么|对不对|真的)"
    r"|(?:可以|行|好|真的|要不要|可不可以)吗[?？]?$"
)
_FRESH = re.compile(
    r"^(?:改[成为按]|换[成为]|(?:现在|这次|重新)?(?:请|再|帮我|麻烦)?(?:算|查|写|给|列|求|比较|估|解释|翻译))"
    r"|(?:多少|几(?:个|件|份|人|次)|怎样|为何|为什么|怎么|如何|哪[个里]|什么时候|什么地方)"
)
_CLAUSE = re.compile(r"[，,；;：:。]")
_REQUIRES_BODY = {"更正","修改","替换","改为","改成","换成","更换为"}


# A complete, target-free speech act can only *pause* an unfinished
# question on this port. Never infer an external operation or silently
# revoke a question from a verb embedded in another instruction.
_WITHOUT_OBJECT = re.compile(rf"{_POLITE}(?:{_WITHDRAW}|{_NO_REPLY})了?吧?")
_STOP_LEAD = re.compile(rf"{_POLITE}先?(?:不用|不必|不要)(?:再)?[\u3400-\u9fff]{{1,12}}")


def pause_request(text):
    clauses = [part.strip() for part in _CLAUSE.split(text.rstrip("。！!"))]
    if not clauses or not _WITHOUT_OBJECT.fullmatch(clauses[-1]):
        return False
    # A preceding negative imperative can corroborate a stop. Reports,
    # conditions, quotes and a named object of cancellation cannot.
    return (len(clauses) == 1 or len(clauses) == 2
            and bool(_STOP_LEAD.fullmatch(clauses[0])) and not re.search(_WITHDRAW, clauses[0]))


@dataclass(frozen=True)
class Edit:
    seq: int | None = None
    topic: str | None = None
    replacement: str | None = None
    unclear: bool = False
    choice: bool = False
    keep: bool = False
    calculation: bool = False
    # A proposal may refer to the owner's ordinary questions. A weak reference
    # can never retire even the only open one before the user identifies it.
    repair: bool = False
    select: bool = False
    evidence: str = ""
    fragment: tuple[str, str] | None = None
    pin: bool = False


def numbered_edit(text):
    """No arbitrary slash commands, target guessing or implicit side effects."""
    if match := _CANCEL.fullmatch(text):
        return Edit(seq=int(match[1]))
    if match := _REVISE.fullmatch(text):
        return Edit(seq=int(match[1]), replacement=match[2].strip())
    return None


# References, error reports, and replacements are separate acts. Never
# infer a change from similar content (two multiplications can both be wanted).
_CORRECT = re.compile(rf"{_POLITE}(?:改成|改为|换成|换为|更换为|替换为)\s*(.+)")
_ANCHOR = re.compile(r"(?:上|刚才|前面|之前)(?:一|那|这)?(?:个|条|道|次|句)?"
                     r"(?:提问|问题|请求|计算|题|问|答案)?")
_REJECTION = re.compile(r"(?:[\u3400-\u9fff]{0,2}错了?|有误|不对|作废)")
_UNSAFE = re.compile(r"[“”「」‘’\"'？?]|没|无误|如果|假如|要是|不要|不用|并非|别改")


def _repair(head, rest):
    """Two independent cues for a direct edit. Otherwise offer a choice.

    A task proposal has no authority over settings, private reads or tools.
    The session subjects the replacement to the same checks as a numbered edit.
    """
    action = _CORRECT.fullmatch(rest)
    if not action or not head or _UNSAFE.search(head):
        return None
    new = action[1].strip()
    if not new or _QUALIFIER.search(new) or len(new) > 1000:
        return Edit(unclear=True)
    # Require a full previous-question pointer, not the prefix of a named object.
    for i in range(len(head) - 1, 0, -1):
        anchor, report = head[:i].strip(), head[i:].strip()
        if len(anchor) < 2 or not _ANCHOR.fullmatch(anchor):
            continue
        if (_REJECTION.fullmatch(report) and not report.startswith(("不", "未", "非"))
                or report == "不对"):
            stem = report.removesuffix("了")
            evidence = stem[:-1] if stem.endswith("错") else ""
            return Edit(replacement=new, repair=True, evidence=evidence)
    # A stand-alone objection doesn't identify which prior answer was wrong.
    if _REJECTION.fullmatch(head) or _ANCHOR.fullmatch(head):
        return Edit(replacement=new, repair=True, select=True)
    return None


def _clauses(text):
    """An activity stop may reinforce a separate withdrawal, never replace it."""
    pieces = _CLAUSE.split(text, maxsplit=1)
    if not re.search(_WITHDRAW, text):
        return pieces
    if len(pieces) == 2:
        first, rest = map(str.strip, pieces)
        stop = _STOP_ACTIVITY.fullmatch(first)
        if stop and not re.search(r"撤|取|改|作废|停|保留|别|不|要", stop["verb"]):
            candidate = _CLAUSE.split(rest, maxsplit=1)
            head = candidate[0].strip().removesuffix("吧")
            if len(head) <= 65:
                act = _PREFIX.fullmatch(head) or _SUFFIX.fullmatch(head)
                if act and re.fullmatch(_WITHDRAW + "了?", act["action"]):
                    pieces = candidate
    pieces[0] = pieces[0].strip().removesuffix("吧")
    return pieces


def parse_edit(text):
    """Only the head clause may retire a request, never a quoted occurrence."""
    text = text.strip()
    if text.startswith("/"):
        return numbered_edit(text)
    if pin := _PIN.fullmatch(text):
        return Edit(seq=int(pin[1]), pin=True)
    if keep := _KEEP.fullmatch(text):
        return Edit(seq=int(keep[1]), keep=True)
    if pick := _CONFIRM.fullmatch(text):
        return Edit(seq=int(pick[1]), choice=True)
    bare = text.rstrip("。！!")
    if span := _SPAN.fullmatch(bare.removesuffix("吧")):
        named = _LABEL.fullmatch(span["target"])
        return Edit(seq=int(named[1]) if named else None, fragment=(span["old"], span["new"]))
    pieces = _clauses(bare)
    head = pieces[0].strip()
    if len(head) > 65 or not head:
        return None
    imperative = _PREFIX.fullmatch(head)
    action = imperative or _SUFFIX.fullmatch(head)
    if not action:
        return _repair(head, pieces[1].strip()) if len(pieces) == 2 else None
    # Whitespace separating a command and its subject is not part of the
    # reference. Preserve inner boundaries (1 4 must never become 14).
    target = action["what"].strip()
    name = _NAMED.fullmatch(target)
    label = _LABEL.fullmatch(target)
    withdraw = re.fullmatch(rf"(?:{_WITHDRAW}|{_NO_REPLY})了?", action["action"])
    weak = _WEAK.fullmatch(target) and withdraw
    relative = _RELATIVE.fullmatch(target) if withdraw else None
    if not (name or label or weak or relative or _PREV.fullmatch(target)):
        # A direct request without a trusted referent needs clarification.
        # A reported operation, a quotation or an ordinary question does not
        # acquire permission to change anything through this path.
        if imperative and _UNRESOLVED.fullmatch(target):
            return Edit(unclear=True)
        return None
    rest = pieces[1].strip() if len(pieces) == 2 else None
    # A change operator may attach directly to the next ordinary verb.
    # Parse the verb again using the same grammar and local permission checks.
    # Numbered commands keep the exact payload provided by their caller.
    if rest and rest[0] in "改换" and not _FRESH.match(rest) and _FRESH.match(rest[1:].lstrip()):
        rest = rest[1:].lstrip()
    if rest is not None and (not rest or _QUALIFIER.search(rest) or not _FRESH.search(rest)):
        return Edit(unclear=True)
    if action["action"] in _REQUIRES_BODY and not rest:
        return Edit(unclear=True)
    return Edit(seq=int(label[1]) if label else None,
                topic=name["name"] if name else None, replacement=rest,
                calculation=bool(name and target.endswith("的计算") or relative and relative["kind"] == "计算"),
                repair=bool(weak), select=bool(weak and not rest))


def replacement_parts(text):
    """Check the proposed task as well as the words introducing it.

    A change marker must not conceal a local operation. Do not unwrap nested
    corrections, execute their contents, or change the prompt sent for an
    ordinary task.
    """
    link = re.compile(r"(?:改[成为]|换[成为]|更换为|[改换](?=\S))(?:这样|这个|如下)?[ ，,:：]*")
    marker = link.match(text)
    if not marker:
        return (text,)
    body = text[marker.end():].strip()
    if not body or link.match(body) or _QUALIFIER.search(body):
        return ()
    return text, body


def edit_command(request, replacement=None):
    if type(request) is not int or not 0 < request < 10**16:
        raise ValueError("请提供本输入口的原问题序号")
    if replacement is None:
        return f"/撤 {request}"
    if not isinstance(replacement,str) or not replacement.strip():
        raise ValueError("请给出完整替代问题")
    return f"/改 {request} {replacement.strip()}"


def mentions(text, name):
    """Resolve a heading, never a substring found somewhere in the body.

    The explicit 【title】 form works in every domain. For unmarked Chinese
    text require the whole opening field or a subject introducing a quantity.
    Ambiguous names are left to an explicit per-stream question number.
    """
    text = text.strip()
    if text.startswith("【"):
        title, end, _ = text[1:].partition("】")
        return bool(end and title == name)
    if name.isascii() and any(c.isalpha() for c in name) and any(c.isdigit() for c in name):
        # A single, distinct code in the leading field also identifies the
        # request. Don't bind to quoted text or pick a side of a comparison.
        lead = re.split(r"[，,:：。；;？！?!]", text, maxsplit=1)[0]
        ids = [s for s in lead.split() if re.fullmatch(r"[A-Za-z0-9_-]+", s)
               and any(c.isalpha() for c in s) and any(c.isdigit() for c in s)]
        return ids == [name] and not any(c in lead for c in "“”「」‘’\"'")
    if not text.startswith(name):
        return False
    tail = text[len(name):]
    return (not tail or tail[0] in "，,:：。；;？！?!"
            or re.match(r"(?:有|分) *[0-9]", tail) is not None)


_CALCULATION = re.compile(rf"{_POLITE}(?:算|计算|核算|估算)(?:一下)?([\u3400-\u9fff]+)")
_QUANTITY = re.compile(r"([0-9]{1,9})([\u3400-\u9fff]{1,16})([0-9]{1,9})([\u3400-\u9fff]{1,16})")


_VALUE = r"[+-]?[0-9]{1,15}(?:[.][0-9]{1,12})?"
_EXPRESSION = re.compile(
    rf"{_POLITE}(?:[\u3400-\u9fff]{{0,3}}算(?:一下)?)? *"
    rf"{_VALUE}(?: *[+*/xX×乘÷−-] *{_VALUE}){{1,12}}(?:[=？?。] *)?"
)


def is_calculation(text):
    """Shape of a standalone arithmetic request; no evaluation of its content."""
    if _EXPRESSION.fullmatch(text):
        return True
    title, *rest = _CLAUSE.split(text, maxsplit=2)
    return bool(rest and _CALCULATION.fullmatch(title.strip())
                and _QUANTITY.fullmatch("".join(rest[0].split())))


def quantity_change(text, edit):
    """A named calculation can be qualified by a repeated quantity relation.

    An incomplete heading alone never permits cancellation. Require a
    calculation request, a topic at the start of its title, the same units
    and relation, one unchanged operand, and exactly one numeric change.
    """
    if not (edit.calculation and edit.topic and edit.replacement):
        return False
    parts = replacement_parts(edit.replacement)
    if not parts:
        return False
    title, *rest = _CLAUSE.split(text, maxsplit=2)
    calc = _CALCULATION.fullmatch(title.strip())
    if not rest or not calc or not calc[1].startswith(edit.topic):
        return False
    def fields(value):
        return _QUANTITY.fullmatch("".join(value.split()))
    old = fields(rest[0])
    new = fields(_CLAUSE.split(parts[-1], maxsplit=1)[0])
    if not old or not new or old[2] != new[2] or old[4] != new[4]:
        return False
    return (int(old[1]) != int(new[1])) != (int(old[3]) != int(new[3]))


@dataclass(frozen=True)
class QuestionJob(UserTurn):
    """A cooperative provider can exit promptly after its question is retired.

    Only host code sees wait_cancelled. Messages stay identical to UserTurn.
    The provider must still return a Reply including any observed usage.
    """
    def __post_init__(self):
        # A thread synchronizer is not message content. Keep asdict and
        # serialization compatible with an ordinary provider request.
        object.__setattr__(self, "_stop", Event())

    def wait_cancelled(self, timeout=0):
        return self._stop.wait(timeout)


class Questions:
    """Single-consumer records, no global history. The host sets the input limit."""

    def __init__(self):
        self.current = {}
        self.last = {}
        self.previous = None
        self.retired = set()
        self.inflight = {}
        self.unwritten = set()
        self._offers = {}
        self._choice = None
        self.pauses = {}

    def admit(self, event):
        self.previous = self.last.get(event.key)
        self.last[event.key] = event.seq
        # Every owner turn consumes this stream's offer. Other streams and
        # asynchronous sources can neither consume nor confirm it.
        previous = self._offers.pop(event.key, None)
        self._choice = None
        if previous and event.source == "chat":
            at, seq, choices, body = previous
            if self.previous == seq and 0 <= event.at - at < 60_000:
                self._choice = event.key, event.seq, choices, body

    def remember(self, event):
        self.current.setdefault(event.key, {})[event.seq] = event.value
        self.unwritten.add((event.key, event.seq))

    def written(self, event):
        self.unwritten.discard((event.key, event.seq))

    def discard(self, event):
        self.current.get(event.key, {}).pop(event.seq, None)
        self.unwritten.discard((event.key, event.seq))
        if self.paused(event.key, event.seq):
            self.release(event.key, event.seq, single=True)

    def matches(self, event, edit):
        active = self.current.get(event.key, {})
        if edit.calculation and edit.topic is None:
            return [i for i, text in active.items() if i < event.seq and is_calculation(text)]
        return [i for i, text in active.items() if i < event.seq and
                (mentions(text, edit.topic) or quantity_change(text, edit))]

    def pin(self, event, n):
        """Hold one unwritten answer without making an implicit cancellation offer."""
        from .owner import _OwnerChat, _WorkTurn
        if (type(event) not in (_OwnerChat, _WorkTurn) or type(n) is not int or not 0 < n < event.seq
                or self.last.get(event.key) != event.seq or (event.key, n) not in self.unwritten
                or self.paused(event.key, n)):
            return False
        self.pauses.setdefault(event.key, []).append({n})
        return True

    def paused(self, key, seq):
        return any(seq in group for group in self.pauses.get(key, ()))

    def release(self, key, seq, *, single=False):
        """Resolve a scoped stop, or explicitly keep just one candidate."""
        groups = self.pauses.get(key, [])
        if single:
            for group in groups:
                group.discard(seq)
        self.pauses[key] = [g for g in groups if g and seq not in g]

    def offer(self, event, edit):
        if edit.repair:
            options = tuple(i for i in self.current.get(event.key, {}) if i < event.seq)
        elif not edit.unclear and (edit.topic or edit.calculation):
            options = tuple(self.matches(event, edit))
        else:
            return
        self._hold(event, options, edit.replacement)

    def interrupt(self, event):
        """A missing object is a question for the user, not a tool request."""
        if not pause_request(event.value):
            return None
        options = tuple(i for i in self.current.get(event.key, {})
                        if i < event.seq and (event.key, i) in self.unwritten)
        if not options:
            return "本入口没有等待答复的普通问题。未执行其他操作。要撤回旧答复，请用 /撤 题号。"
        self._hold(event, options, None)
        return "你要撤回哪道提问？未更改任何外部事项。" + self.hint(event)

    def _hold(self, event, options, replacement):
        if not options:
            return
        # Pausing an ambiguous cancellation is reversible. Never cancel by
        # inference. Only the next owner turn may accept this offer implicitly.
        self._offers[event.key] = event.at, event.seq, options[-4:], replacement
        if replacement is None:
            groups = self.pauses.setdefault(event.key, [])
            linked = set(options)
            if linked not in groups:
                groups.append(linked)

    def disarm(self, event):
        """Drop only the unseen choice. Preserve reversible holds and explicit controls."""
        return self._offers.pop(event.key, None) is not None

    def proposal(self, event, edit):
        if not edit.choice:
            return edit
        item = self._choice
        if not item or item[:2] != (event.key, event.seq) or edit.seq not in item[2]:
            return Edit(unclear=True)
        return Edit(seq=edit.seq, replacement=item[3])

    def splice(self, event, edit):
        """Only the named ordinary user turn, never its answer, a mail row or tool output."""
        target = self.resolve(event, edit)
        if target is None:
            return Edit(unclear=True)
        prior = self.current[event.key][target]
        old, new = edit.fragment
        start = prior.find(old)
        if (start < 0 or prior.find(old, start+1) != -1 or old == new or not new.strip()
                or len(prior)-len(old)+len(new) > 2000):
            return Edit(unclear=True)
        return Edit(seq=target, replacement=prior[:start]+new+prior[start+len(old):])

    def resolve(self, event, edit):
        active = self.current.get(event.key, {})
        edit = self.proposal(event, edit)
        if edit.unclear or edit.select or (edit.repair and len(active) != 1):
            return None
        if edit.evidence and edit.evidence not in active.get(self.previous, ""):
            return None
        if edit.topic is not None or edit.calculation:
            hits = self.matches(event, edit)
            return hits[0] if len(hits)==1 else None
        wanted = self.previous if edit.seq is None else edit.seq
        return wanted if wanted in active and wanted < event.seq else None

    def awaiting_selection(self, event, now):
        offer = self._offers.get(event.key)
        return bool(offer and 0 <= now - offer[0] < 60_000 and event.seq in offer[2])

    def hint(self, event):
        offer = self._offers.get(event.key)
        numbers = offer[2] if offer else list(self.current.get(event.key, {}))[-4:]
        examples = "可核对的提问序号有 " + "、".join(map(str,numbers)) + "。" if numbers else "没有可确认的普通提问。"
        if offer:
            action = "替换" if offer[3] is not None else "撤回"
            examples += (f"要{action}其中一题，请在下一句、60 秒内说“确认提问 序号”。"
                         "选定前请勿把原答复当成新答案。")
        if (offer and offer[3] is None) or (not offer and self.pauses.get(event.key)):
            return ("未撤回。候选答复暂存，确认前不再发出。" + examples +
                    "也可用“/撤 序号”撤回某一题，或“保留提问 序号”取回指定题。")
        return ("未撤回或替换任何问题，原答复仍可能送达。" + examples +
                "请用“撤回提问 序号”、“/撤 序号”或“/改 序号 完整新问题”。设置和查信请单独提出。")

    def started(self, job):
        if isinstance(job, QuestionJob):
            event = job.events[0]
            self.inflight[event.key, event.seq] = job._stop

    def finished(self, job):
        if job.kind == "chat":
            event = job.events[0]
            self.inflight.pop((event.key, event.seq), None)

    def retire(self, key, seq):
        del self.current[key][seq]
        self.unwritten.discard((key, seq))
        self.release(key, seq)
        self.retired.add((key, seq))
        if signal := self.inflight.get((key, seq)):
            signal.set()

    def obsolete(self, job):
        if job.kind != "chat":
            return False
        event = job.events[0]
        return (event.key, event.seq) in self.retired
