"""Route one authenticated person's input. Never feed this port messages from others."""
from dataclasses import InitVar, dataclass, field
import re
import unicodedata

from .domain import Event, parse_rule, watch_command
from .group_priority import preference
from .spoken_mail import ONCE_TEXT, once_term
from .ingress import LiveInbox
from .mail_settings import delivery_choice, mail_plan
from .questions import edit_command, numbered_edit

SHORT = {"/停": "暂停所有提醒", "/开": "恢复全部提醒", "/查": "现在的提醒设置是什么？"}
DEMO = {"来信": ("inbox", "letter"), "公告": ("organizer", "gate"), "群聊": ("group", "line")}


_METER_QUERY = re.compile(r"(.+?)现在还剩多少[？?]?")
METER_PREFIX = "meter/"


def meter_read(question):
    """Resolve the built-in device query namespace without granting access.

    The same input must never turn into a provider question inside an edit,
    even if this host does not have the device adapter enabled.
    """
    if question == "查看设备关注":
        return "meter_settings"
    if question.startswith("查设备 "):
        return METER_PREFIX + question[4:].strip()
    match = _METER_QUERY.fullmatch(question)
    return METER_PREFIX + match[1] if match else None


class _OwnerChat(Event):
    """Only owner input may refer to earlier ordinary tasks on this port."""
    __slots__ = ()


@dataclass(frozen=True)
class _LiteralQuestion(Event):
    """A trusted standalone task. Legacy Event(**asdict(...)) must reject it."""
    literal: bool = field(default=True, init=False)


@dataclass(frozen=True, kw_only=True)
class _AnswerEdit(Event):
    """A host-selected target, never inferred from the content of a message."""
    request: int


class _OwnerLookup(Event):
    """A request from the trusted foreground port. Not a wire-level Event field."""
    __slots__ = ()


@dataclass(frozen=True, kw_only=True)
class _WorkTurn(Event):
    """Trusted input. A host stamp survives queue admission, never a wire event."""
    authority: InitVar[int | None] = None

    def __post_init__(self, authority):
        super().__post_init__()
        object.__setattr__(self, "authority", authority)


def _line(line):
    # Spaces emitted by different keyboards are input separators, not
    # control characters. Keep multiplicity and never normalize punctuation,
    # digits, line breaks, directions or ordinary payload characters.
    if isinstance(line, str) and len(line)<=2000 and not line.isprintable():
        line = "".join(" " if unicodedata.category(c) == "Zs" else c for c in line)
    if (not isinstance(line, str) or not line.isprintable() or not line.strip()
            or len(line) > 2000):
        raise ValueError("本人输入须为一行可见文字，至多 2000 字")
    text = line.strip()
    return text


def user_turn(line):
    """Parse one complete, printable turn. This does not establish who typed it."""
    text = _line(line)
    if text == "退出" or text.partition(" ")[0] in DEMO and " " in text:
        raise ValueError("此处只收本人提问和设置。模拟来源与退出须由应用处理")
    if numbered_edit(text):
        return "chat", text
    text = SHORT.get(text, text)
    if text.startswith("/"):
        raise ValueError("短命令未识别。只支持 /停、/开、/查。")
    if text.startswith(ONCE_TEXT) or once_term(text) is not None:
        return "chat", text
    setting = (parse_rule(text) or delivery_choice(text) or mail_plan(text)
               or watch_command(text) is not None or preference(text) is not None)
    return ("control" if setting else "chat"), text


@dataclass(frozen=True)
class OwnerInput:
    """One trusted input stream in a single-person LiveInbox.

    Authenticate the person in your application. Never derive this handle or its
    key from mail. Increase seq across commands AND questions. A successful post
    confirms queue admission only. Wait for the receiver to confirm the effect.
    """
    box: LiveInbox
    key: str = "manual"

    def __post_init__(self):
        if (not isinstance(self.box, LiveInbox) or not isinstance(self.key, str)
                or not re.fullmatch("[a-z0-9_-]{1,64}", self.key) or self.key == "prefs"):
            raise ValueError("请提供本人的收件队列和独立输入键，prefs 为演示保留")

    def cancel(self, seq, request, *, issued=None, timeout=1.0):
        """Withdraw one ordinary question posted on this same authenticated port."""
        return self.post(seq, edit_command(request), issued=issued, timeout=timeout)

    def revise(self, seq, request, question, *, issued=None, timeout=1.0):
        """Replace a question with a complete, standalone ordinary question."""
        if not isinstance(question, str):
            raise ValueError("请给出完整替代问题")
        return self.post(seq, edit_command(request, question), issued=issued, timeout=timeout)

    def edit_answer(self, seq, request, text, *, issued=None, timeout=1.0):
        """Edit an already delivered reply in a live conversation on this port.

        Pass the selected reply's answer_to. Match the port in the host UI.
        Only the receiver can confirm the target was still available.
        """
        if type(request) is not int or type(seq) is not int or not 0 < request < seq < 10**16:
            raise ValueError("请选择本入口先前收到的答复，使用递增的输入序号。")
        event = _AnswerEdit(self.box.clock(), "chat", self.key, seq, _line(text), issued,
                            request=request)
        return self.box._admit(event, timeout, ordered=True)

    def edit_line(self, seq, line, *, issued=None, timeout=1.0):
        """Optional keyboard command. Only call from a trusted conversation UI."""
        choice = re.fullmatch(r"改答 +([1-9][0-9]{0,15}) +(.+)", _line(line))
        if not choice:
            raise ValueError("请按“改答 题号 修改内容”输入。")
        return self.edit_answer(seq, int(choice[1]), choice[2], issued=issued, timeout=timeout)

    def work(self, seq, text, *, issued=None, timeout=1.0):
        """A foreground question in the assigned-work view. Uses the same ordered stream."""
        event = _WorkTurn(self.box.clock(), "chat", self.key, seq, _line(text), issued)
        return self.box._post_work(event, timeout)

    def post_once(self, seq, text, *, issued=None, timeout=1.0):
        """Dedicated lookup widget. Never send a malformed request to ordinary chat."""
        source, value = user_turn(text)
        if source != "chat" or once_term(value) is None:
            raise ValueError("未提交。请单独输入“只查一次来信 关键词”。")
        return self.post(seq, value, issued=issued, timeout=timeout)

    def _question(self, seq, value, issued):
        return _OwnerChat(self.box.clock(), "chat", self.key, seq, value, issued)

    def post(self, seq, text, *, issued=None, timeout=1.0):
        source, value = user_turn(text)
        if source == "chat" and once_term(value) is not None:
            # The tag travels with this immutable request, including a capacity
            # wait. Never infer the route from a key, ordered=True, or the body.
            request = _OwnerLookup(self.box.clock(), source, self.key, seq, value, issued)
            return self.box._admit(request, timeout, ordered=True)
        if source == "chat":
            request = self._question(seq, value, issued)
            return self.box._admit(request, timeout, ordered=True)
        return self.box.post(source, self.key, seq, value, issued=issued, timeout=timeout, ordered=True)
