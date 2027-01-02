"""Small, closed operations for an authenticated owner's assignment inbox.

Only a complete request can authorize an effect. There is no classifier, no
industry knowledge, and no path from the text of an assignment to a control.
"""
import re

_SCOPE = r"(?:分派事项|待办(?:事项)?|任务|事项)"
_URGENT = rf"(?:急事|紧急(?:的)?{_SCOPE}|紧急的|急的)"
_ORDINARY = rf"(?:普通|一般|不紧急|非紧急)(?:的?{_SCOPE}|的)"
_ALERT = r"(?:提醒|通知|打扰|打断|叫)(?:我)?"
_ONLY = r"(?:只|仅)(?:需|要)?"
_DOMAIN = re.compile(rf"(?:我的|(?P<owner>(?:分派|指派|分配)给我的))?{_SCOPE}(?:里|中|方面)?")
_URGENT_ONLY = re.compile(rf"{_ONLY}(?:"
                          rf"{_ALERT}{_URGENT}|(?:把|让)?{_URGENT}(?:才)?{_ALERT})")
_URGENT_ON = re.compile(rf"{_URGENT}(?:要|照常|仍然|还要|还是)?{_ALERT}")
_ORDINARY_OFF = re.compile(rf"{_ORDINARY}(?:都|先)?(?:不要|不用|别|无需)(?:再)?{_ALERT}")
_CONTEXT = re.compile(r"我(?:现在|这会儿)?(?:正|正在|在)?忙(?:着(?P<activity>[\u3400-\u9fff]{1,8}))?")
# This open class can only trigger a local question, never an effect.
_PROGRESS = re.compile(r"[\u3400-\u9fff]{1,12}正在[\u3400-\u9fff]{1,12}")
_CLAUSE = re.compile("[，,；;。]")
_SUBJECT = re.compile(_SCOPE)
_LITERAL = re.compile(r"(?:查待办|在待办中查) +([\w-]{2,32})")
_NOW = r"(?:现在|等会儿?|一会儿?|接下来|待会儿?)?"
_PERSON = rf"(?:请问[，,]?)?{_NOW}我{_NOW}(?:应该|该|需要|要|得)"
# How-to and writing questions are not an implicit request for a document.
_WHERE = r"(?:去|到|在)(?:哪儿|哪里|什么地方)"
_ACTION = re.compile(rf"{_PERSON}{_WHERE}([\w-]{{2,24}}?)(?:呢|呀)?")
_OTHER = re.compile(r"明天|昨天|历史|以前|假如|如果|顺便|同时|然后|并且|和|或者|还是|转告|原文|通知我|提醒我")


def task_policy(text):
    """A complete directive, a request for scope, or no local interpretation."""
    if not 4 <= len(text) <= 112 or not text.isprintable() or any(c in text for c in "?？"):
        return None
    line = text.strip().rstrip("。！!").replace(" ", "")
    clauses = _CLAUSE.split(line)
    busy = _CONTEXT.fullmatch(clauses[0])
    progress = not busy and _PROGRESS.fullmatch(clauses[0])
    if busy or progress:
        clauses.pop(0)
    if not 1 <= len(clauses) <= 2 or not any(_SUBJECT.search(c) for c in clauses):
        return None
    owner = False
    effects = set()
    for clause in clauses:
        clause = clause.removeprefix("请")
        if domain := _DOMAIN.match(clause):
            owner |= domain["owner"] is not None
            clause = clause[domain.end():]
        if _URGENT_ONLY.fullmatch(clause):
            effects.add("only")
        elif _URGENT_ON.fullmatch(clause):
            effects.add("on")
        elif _ORDINARY_OFF.fullmatch(clause):
            effects.add("off")
        else:
            return None
    if effects not in ({"only"}, {"only", "off"}, {"on", "off"}):
        return None
    if (busy or progress) and "off" not in effects:
        return None
    if progress or (owner and "只要" in line):
        return "clarify"
    if busy and busy["activity"]:
        return "clarify"
    return "assigned_urgent" if owner else "urgent"


def urgent_only(text, *, literal_head=False):
    # Do not newly reject an ordinary multiline document because its first
    # line, in isolation, would be a valid request on the assignment port.
    op = task_policy(text)
    return op == "urgent" or (op == "assigned_urgent" and not literal_head)


def task_term(text):
    """A literal search target, never authority to retrieve, infer, or edit."""
    if len(text) > 100:
        return None
    line = text.strip().rstrip("。？?")
    if request := _LITERAL.fullmatch(line):
        return request[1]
    if request := _ACTION.fullmatch(line):
        term = request[1]
        if not _OTHER.search(term):
            return term
    return None
