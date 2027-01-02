"""One finite personal session for live adapters and trusted local playback.

The user owns chat/control. External adapters can bind an ordinary source.
A successful receiver acknowledgement only confirms a local write.
"""
from contextlib import contextmanager
from http.client import HTTPException
from dataclasses import asdict, dataclass, replace
import heapq
import re
import sys
import time

from .changes import MailChanges
from .confirmation import Confirmations, Written
from .group_review import GroupPick, GroupReview
from .group_priority import catalogue, handle as handle_preview, preference
from .disclosure import CheckedConsole
from .recovery import ONCE
from .domain import parse_rule, watch_command
from .mail_settings import delivery_choice, mail_plan
from .ingress import LiveInbox, _OrderedControl
from .live import display_line, stub
from .mailboxes import Mailboxes, _Urgent, require_check
from .model import ClientStop, Reply, StreamError, _ObserverError
from .owner import (OwnerInput, _AnswerEdit, _LiteralQuestion, _OwnerChat, _OwnerLookup,
                    _WorkTurn, meter_read, user_turn)
from .conversation import Conversation, ContextQuestion, conversation_control
from .work import Work, WorkIntent
from .questions import HELD_PAGE, QuestionJob, Questions, parse_edit, pause_request, replacement_parts
from .processes import ProofEvent
from .runtime import ReplayInput, dispatch
from .sources import FILE_SOURCES


# A notice is never authority. It helps when a person intended a change but
# entered ordinary chat instead. Do not show an invented model receipt as fact.
_SETTING = re.compile(
    r"提醒|推送|通知|免打扰|勿扰|静音|打断|暂停|恢复|关注|弹窗|设置|别吵|别打扰|"
    r"消息.{0,12}(?:弹|照常|停|开|关|发给我|别发|打扰)|(?:停|开|关|发|弹).{0,8}消息"
)
_WRITING = re.compile(
    r"翻译|译成|翻成|改写|转述|复述|抄|照读|引用|原样|重复|润色|逐字|写一遍|拟写|"
    r"造句|台词|示例|创作|反义|近义|同义|标语|文案|输出|怎么写|怎么说|什么意思"
)
# Only classify an otherwise unresolved question immediately after a request.
# A new subject or an explicit writing task still goes to ordinary chat.
_DEPENDENT = re.compile(r"^(?:[你我他她它这那其咱]|(?:所以|然后|接着|接下来|刚才|还有|那么|后来|之前|到底|应该|需要|要不要|上面|上头|信里|里面|能再|可否再|可以再))")
_INTERROGATIVE = re.compile(r"[?？]$|哪|谁|什么|怎么|几|多少|如何|能否|是否|吗$")


def _dependent_question(text):
    text = text.strip()
    return (0 < len(text) <= 80 and _DEPENDENT.search(text) and _INTERROGATIVE.search(text)
            and not _WRITING.search(text))


_CLAIM = re.compile(
    r"(?:好的?|没问题|行|可以)?[！!，,。 ]*(?:我|现在)?(?:已(?:经)?|刚才)?"
    r"(?:帮你|为你|替你)?(?:把|将)?(?:所有|全部|全局|各种)?(?:的?主动)?(?:提醒|推送|通知|消息)?"
    r"(?:都|全都)?(?:已(?:经)?)?(?:暂停|恢复|停用|关闭|打开|开启|关掉|停掉|静音|"
    r"(?:不会|不)再(?:弹出?|发送?|打扰))了?(?:所有|全部|全局|各种)?(?:的?主动)?"
    r"(?:提醒|推送|通知|消息|你)?了?[。！! ]*"
)


@dataclass(frozen=True)
class Message:
    """One visible line. 'admitted' counts input rows processed before this write."""
    at: int
    kind: str
    label: str
    text: str
    admitted: int

    @property
    def origin(self) -> tuple[str, int] | None:
        """Live return address within this session. Never an access grant or edit token."""
        key = getattr(self, "owner_key", None)
        seq = getattr(self, "input_seq", getattr(self, "answer_to", None))
        return (key, seq) if key is not None and seq is not None else None

    def line(self):
        return f"{self.at:6} ms  {self.label}  {self.text}\n"


@dataclass(frozen=True)
class ReplyMessage(Message):
    """The owner input sequence is bound outside any provider text."""
    answer_to: int
    owner_key: str | None = None

    def linked_line(self):
        """Opt-in human display. Keep the three ordinary terminal columns."""
        return f"{self.at:6} ms  {self.label}  〔提问 {self.answer_to}〕 {self.text}\n"


@dataclass(frozen=True)
class WorkOptions(Message):
    """UI actions chosen locally. Submit only after a deliberate user selection."""
    answer_to: int
    choices: tuple[str, ...]


@dataclass(frozen=True)
class QuestionNotice(WorkOptions):
    """Locally generated, scoped choices, separate from provider output."""
    targets: tuple[int, ...]
    owner_key: str | None = None


@dataclass(frozen=True)
class MailMessage(Message):
    """Trusted link to a full original in this session only, never a source key.

    Available with track_mail=True. The status is current, unavailable, or
    conflict. A change never asserts that a task has been completed or cancelled.
    """
    reference: str
    mail_status: str
    previous: str | None = None  # acknowledged, superseded R number with its own grant


@dataclass(frozen=True)
class MailCorrections(Message):
    """One body-free acknowledgement covering exactly these visible R numbers."""
    references: tuple[str, ...]
    mail_status = "unavailable"


@dataclass(frozen=True, kw_only=True)
class _LiveRoute:
    """Live return address, excluded from raw capture and playback."""
    owner_key: str
    input_seq: int


@dataclass(frozen=True)
class LocalMessage(Message, _LiveRoute):
    """An owner echo or local result. Its input number is not an editable draft."""


@dataclass(frozen=True)
class LocalMailMessage(MailMessage, _LiveRoute):
    """A linked mail read retains its own R reference and status."""


@dataclass(frozen=True)
class LocalWorkOptions(WorkOptions, _LiveRoute):
    """A work menu belongs to the window which asked for it."""


def terminal(note, *, show_sequence=False):
    """One write and flush. The structured answer link is independent of rendering."""
    line = note.linked_line() if show_sequence and isinstance(note, ReplyMessage) else note.line()
    stream = sys.stdout
    n = stream.write(line)
    if type(n) is not int or n != len(line):
        raise OSError("终端未确认完整写入")
    stream.flush()
    return True


@dataclass(frozen=True)
class Source:
    """Bind trusted adapter code to one origin. This is not a permission sandbox."""
    _box: LiveInbox
    name: str

    def __post_init__(self):
        if not isinstance(self._box, LiveInbox) or self.name not in FILE_SOURCES:
            raise ValueError("请绑定一个外部来源，不能代理本人提问或设置")

    def post(self, key, seq, value, *, issued=None, timeout=1.0):
        return self._box.post(self.name, key, seq, value, issued=issued, timeout=timeout)


def check_script(events):
    """Preflight a trusted local script before any instruction or model call."""
    seen = {}
    last_personal = {}
    for no, e in enumerate(events, 1):
        if type(e) is _LiteralQuestion:
            raise ValueError("整段提问仅适用于本人实时入口，不能作为旧版回放脚本。")
        if isinstance(e, ProofEvent):
            raise ValueError("本机校验记录只支持隔离复核，不能当作实时脚本")
        first = seen.setdefault(e.identity, (no, e.value, e.issued))
        if (e.value, e.issued) != first[1:]:
            raise ValueError(f"回放第 {no} 行与第 {first[0]} 行同来源、同键、同版本，"
                             "却有不同正文或发布时间。更正请升高 seq，重投请保留原文与 issued。")
        if e.source == "control":
            if (not (parse_rule(e.value) or delivery_choice(e.value) or mail_plan(e.value))
                    and watch_command(e.value) is None and preference(e.value) is None):
                raise ValueError(f"回放第 {no} 行未识别 control。/停、/开、/查 只给键盘或 OwnerInput 使用。"
                                 "请写完整指令，如暂停所有提醒，查询设置请用 chat。")
        if e.source in {"chat","control"}:
            key = (e.source, e.key)
            if e.seq <= last_personal.get(key, 0):
                raise ValueError(f"回放第 {no} 行本人输入未升版，{e.source} 的 seq 须逐次增加。问题和设置不能重投。")
            last_personal[key] = e.seq
    return events


def load_script(path):
    """Read only trusted, locally authored JSONL. A script can issue user commands."""
    from .sources import load_replay
    return check_script(load_replay(path))


class Session(CheckedConsole):
    """One foreground consumer. Create a new session for each source and trial.

    Call run once, or pass this instance directly to its inbox or dispatch.
    The receiver runs on this owner thread. Return True after delivery. A
    live receiver that has already displayed the message may instead return
    Written(future) for delayed confirmation. It must not wait on the session
    or use a mere queue admission as proof of display. Owner routing, read
    coverage and corrections follow actual writes. Delivery counts require
    confirmation. On close or error, run() settles outstanding receipts up
    to their original timeouts, and preserves the first error.
    An unconfirmed write raises, never triggers a hidden retry. The host
    owns transport cleanup. Capture replays local writes, not transport I/O.
    capture=True is only for synthetic examples: it retains raw input, including
    muted content. Never publish internal state or the engine's diagnostic log.
    track_mail=True requires stable source-owned keys and increasing revisions.
    With several accounts, use Mailboxes and its bound posting ports. The checks
    it supplies cannot be overridden. Corrections link to full originals,
    not previews or unread mail. One MailCorrections message may carry several
    references after a pause. The receiver must accept all or fail the write.
    This does not prove a person read the text.
    work="local" adds local assigned-work queries using OwnerInput.work on an
    AssignmentInbox. work="suggest" can send an unresolved owner turn to the
    same provider for a proposal. It cannot authorize a read or change.
    For cheap reads and slow writes, group_resume=True considers up to
    eight earlier receipts before even the first correction on work resume.
    For slow scalar reads retain the default first-item path.
    A source-confirmed urgent assignment may bypass a queue of corrections
    during resume. With urgent_on_ready=True this also applies when there is
    no contention. The first complete prefix still takes priority. A subsequent
    withdrawal may need a correction if the first write already succeeded.
    allow_once=True lets an authenticated OwnerInput request a single current
    original even during a mute. Only opt in where inbox access is still granted.
    Never pass external documents, bot messages or transcript text to that port.

    check_mail(key, seq, purpose) is an optional synchronous host check at each
    direct mail write. Bind a trusted local view of account, revision and access.
    Only True for this exact revision and purpose permits delivery. 'read' covers
    one original, 'push' a proactive original, and 'invalidate' a body-free
    notice about a previously displayed item. Disable combined mail lists when
    checking. Never perform I/O, mutate the session or wait in this callback.
    By default the check and receiver write are separate operations.
    For live tracked mail, mail_commit() may supply a synchronous local context
    manager. It opens before final checks on direct pushes and corrections and
    closes after the actual write, including a grouped correction. It may also
    close with no write. Serialize source and grant changes with that short
    section. Readers must never wait on its lock. Keep the receiver immediate,
    delegate only later acknowledgement to Written. This does not guard chat,
    voluntary reads, remote delivery, or changes invisible to the host.

    Ordinary provider replies and conversation choices carry owner_key and
    answer_to. A live echo or local read carries owner_key and input_seq.
    Use note.origin for either. Only ReplyMessage can identify an editable draft.
    Route unaddressed notices and pushes to a private session-level receiver.
    The legacy synthetic capture omits the extra local routing fields.
    Bind each port to the same authenticated person and this session only.
    cancel and revise invalidate ordinary tasks only. Already issued calls
    still count; replacement questions use their own budget. Delivery of a
    prior result before the edit is followed by a bodyless correction.

    conversation=True allows the ordinary provider on a live OwnerInput to
    see a designated prior task on this same port. Use a provider supporting
    job.response_schema() and structured replies. Do not reuse the port across
    people. Pending questions can be held for clarification. Inspect held and
    pending_confirmation separately from answers and usage().

    Optional group_review(key, seq, purpose) allows ranking up to eight
    ordinary group excerpts. Ranking is a hint. All approved samples
    remain together in one preview. Return True on each exact "review" before
    transfer to the provider and "preview" before local delivery. Bind
    only trusted local identities and sources. This is not a grant to
    change any settings or to forward a direct message. The default
    remains a local preview without a model. No replay of a live grant.

    preview_topics lists public names the owner might use without quotes.
    Matching one creates a local option, never a rule. Render choices only
    from the matching LocalWorkOptions and submit only on a user action.
    An active priority reserves one of at most eight positions locally.
    group_review may then check up to eight additional older matches for
    "preview" only. A grant to show one entry never implies transfer.

    on_chat_limit="report" keeps the inbox open if an ordinary question runs
    out of budget, hits the output limit or encounters a model StreamError.
    Check failure receipts, unanswered and usage(). No request is retried.
    The default retains strict benchmark behavior.
    """
    _work_class = Work
    _local_turns = (_OwnerChat, _AnswerEdit, _OwnerLookup, _OrderedControl, _WorkTurn, _LiteralQuestion)
    _local_types = {Message: LocalMessage, MailMessage: LocalMailMessage,
                    WorkOptions: LocalWorkOptions}

    def __init__(self, source, method="rule_first", *, slots=1, receiver=None, capture=False, window=400,
                 track_mail=False, allow_once=False, check_mail=None, on_chat_limit="raise",
                 work=None, conversation=False, answer_wait_ms=8000, urgent_on_ready=False,
                 group_review=None, confirmation_timeout_ms=5000, max_unconfirmed=64,
                 group_resume=False, preview_topics=(), mail_commit=None):
        if group_review is not None and (capture or not isinstance(source, LiveInbox)):
            raise ValueError("群聊重点摘选仅支持本人的实时入口，不能用旧格式录制")
        self.preview_topics = catalogue(preview_topics)
        self._preview_options = {}
        self._group_review = GroupReview(group_review) if group_review is not None else None
        if type(urgent_on_ready) is not bool:
            raise TypeError("urgent_on_ready 须为布尔值")
        self.urgent_on_ready = urgent_on_ready
        if type(group_resume) is not bool or (group_resume and work is None):
            raise ValueError("group_resume 须为布尔值，成组更正须启用事项视图")
        self.group_resume = group_resume
        self._urgent_keys = {}
        self._drain_to = None
        if type(conversation) is not bool or type(answer_wait_ms) is not int or not 1 <= answer_wait_ms <= 60_000:
            raise ValueError("conversation 须为布尔值，answer_wait_ms 须为 1 至 60000 的整数")
        if conversation and (capture or not isinstance(source, LiveInbox)):
            raise ValueError("对话关联需要本人的实时入口，不能与旧版采集格式合用")
        self._conversation = Conversation(source.clock, answer_wait_ms) if conversation else None
        if type(on_chat_limit) is not str or on_chat_limit not in ("report", "raise"):
            raise ValueError("on_chat_limit must be report or raise")
        self.on_chat_limit = on_chat_limit
        self._zero_chat = False
        self.unanswered = 0
        if type(slots) is not int or slots not in (1, 2):
            raise ValueError("模型并发必须是 1 或 2")
        if type(window) is not int or not 1 <= window <= 60_000:
            raise ValueError("合并窗口应为 1 至 60000 毫秒的整数")
        if receiver is not None and not callable(receiver):
            raise TypeError("接收器应是可调用的函数")
        if type(capture) is not bool:
            raise TypeError("capture must be a bool")
        if isinstance(source, Mailboxes):
            if check_mail is not None:
                raise ValueError("信箱已分别绑定核对函数，不能另传 check_mail")
            check_mail = source._check
        if check_mail is not None:
            require_check(check_mail)
        super().__init__(source=source, method=method, slots=slots, window=window, check_mail=check_mail)
        if capture and check_mail is not None:
            self._mail_checks = []
        if type(track_mail) is not bool:
            raise ValueError("track_mail must be a bool")
        if type(allow_once) is not bool:
            raise ValueError("allow_once must be a bool")
        if allow_once and not isinstance(source, LiveInbox):
            from .schedule import Playback
            if not isinstance(source, Playback):
                raise ValueError("一次查阅只接受本人的实时输入。普通脚本不能授予读取权限。")
        if mail_commit is not None:
            if not track_mail or check_mail is None or not isinstance(source, LiveInbox):
                raise ValueError("本地写入须有实时来源、原件编号和逐件授权")
            require_check(mail_commit)
            self._mail_commit = mail_commit
        self.state.allow_once = allow_once
        self._once_rows = []
        self._recipient_rows = []
        if track_mail:
            self.state.changes = MailChanges(window)
        self.receiver = terminal if receiver is None else receiver
        self._bound = self._provider_reply = False
        self._local_route = None
        self._reading_port = None
        self._personal = {}
        self._private_next = set()
        self._ordinary = Questions()
        self._reserved = {}
        if self._conversation:
            self._conversation.paused = self._ordinary.paused
        self._serving = set()
        self._reply_to = None
        self.capture = capture
        self.source = source
        self.work = None if work is None else self._work_class(self, work)
        if self.work:
            self.mail_denials["waiting"] = 0
            self.mail_denials["retire"] = 0
        self.schedule = None
        self.events, self.writes = [], []
        self.admitted = 0
        self.deliveries = {}
        self._confirmations = Confirmations(self.deliveries, confirmation_timeout_ms, max_unconfirmed)
        self.out.update(retried_personal=0, conflicts=0, unrecognized=0)

    def bind_source(self, source):
        if source is not self._input or self._bound:
            raise ValueError("一次会话只能使用创建时绑定的同一个输入源一次")
        self._bound = True
        if self.capture and isinstance(source, LiveInbox):
            from .schedule import Observed
            self.schedule = self._input = Observed(source)
            return self.schedule
        if self.capture:
            from .schedule import Playback
            if isinstance(source, Playback):
                self.schedule = source

    def _implicit_after_read(self, event):
        return event.key in self._private_next and _dependent_question(event.value)

    def read_turn(self, event):
        """Keep the next implicit mail question local to the same owner port.

        A different port must not consume this restriction. Sequence numbers
        may have gaps. The marker is never a mail identifier or a read grant.
        """
        if type(event) is _AnswerEdit:
            return None  # Only the ordinary edit gate may handle this request.
        implicit = self._implicit_after_read(event)
        if type(event) is _LiteralQuestion and event.key in self._private_next:
            implicit = implicit or _dependent_question(event.value.partition("\n")[0])
        self._private_next.discard(event.key)
        if type(event) is _LiteralQuestion:
            return "mail_boundary" if implicit else None
        if parse_edit(event.value) is not None:
            return None
        intent = super().read_turn(event)
        if intent in ("mail_clarify", ONCE):
            self._private_next.add(event.key)
        elif not intent and implicit:
            return "mail_boundary"
        return intent

    def _handle_control(self, event):
        """Optional bound owner controls, after common admission and retry checks."""
        if watch_command(event.value) is not None:
            return False
        topic = preference(event.value, self.preview_topics)
        if topic is not None:
            handle_preview(self, event, topic)
            return True
        choice = delivery_choice(event.value)
        if choice:
            self.state.expire(event.at)
            if self.attention is None:
                self.log(event.at, "control", "本模式不支持来信筛选，设置未变。")
                return True
            if choice != "show":
                self.attention.enabled = choice == "focus"
                if self.attention.enabled:
                    self.discard_queued(self.attention.can_skip)
            display = ("直送来信中，明确已办或无须行动的只留给你查，不确定的仍提醒。"
                       if self.attention.enabled else "直送来信不再筛掉已办回报。")
            scope = ("当前来信仍处于暂停或限制范围。" if not self.state.mail_allowed
                     else "不补推以前的来信。")
            self.log(event.at, "control", display + scope)
            return True
        plan = mail_plan(event.value)
        if plan:
            if plan.requires_coverage and not self.state.other_alerts_covered(event.at):
                self.emit(event.at, "notice", "待确认",
                          self.state.read("settings_mail_help", event.value, event.at))
                return True
            reason = (self.state.release_mail(event.at, event.key) if plan.release
                      else self.state.change_mail(event.at, plan.setting, owner=event.key))
            if self.attention and not self.state.mail_allowed:
                self.attention.mute()
            self.log(event.at, "control", reason)
            return True
        return False

    def _available(self):
        return next((pair for pair in self._reserved if not self._ordinary.paused(*pair)), None)

    def timer(self):
        if self._available():
            return 0
        due = super().timer()
        if self._conversation:
            other = self._conversation.timer()
            if other is not None:
                return min(due, other) if due is not None else other
        return due

    def _stage_urgent(self):
        # The full prefix check runs first. An owner page may already
        # have served one entry or a later turn muted it.
        if not self._urgent_keys:
            return
        for key in self._urgent_keys:
            if type(self.batch.get(key)) is _Urgent:
                # Keep the exact event for read coverage and last-write checks.
                self.held[key] = self.candidates.pop(key), "rule_urgent", self.batch.pop(key)
        self._urgent_keys.clear()
        if not self.batch:
            self.flush_at = None

    def flush_before_reads(self, at, waiting):
        # The reader projects coverage before flush. It must see these holds.
        self._stage_urgent()
        super().flush_before_reads(at, waiting)

    def _backlog_delivery(self, at):
        """Give due, independently checkable mailbox items one bounded turn.

        Do not advance global expiry, project a read or flush other work over
        admitted but unconsumed input. A later change can still retire a hold.
        """
        self._stage_urgent()
        ready = self.flush_at is not None and at >= self.flush_at
        candidates = []
        for key, (card, route, event) in self.held.items():
            if event is not None and event.source == "inbox" and event.recipient is True:
                candidates.append((not event.urgent, key, card, event))
        if ready:
            for key, event in self.batch.items():
                if event.source == "inbox" and event.recipient is True and key in self.candidates:
                    candidates.append((not event.urgent, key, self.candidates[key], event))
        # A callback may admit a newer revision or revoke permission. Each
        # publish below takes its own snapshot and uses the original gate.
        for _, key, card, event in sorted(candidates, key=lambda x: x[0])[:8]:
            if self.candidates.get(key) == card and self.batch.get(key) is event:
                del self.batch[key], self.candidates[key]
            if not self.state.current(card):
                if key in self.held and self.held[key][0] == card:
                    del self.held[key]
                continue
            self.held[key] = card, "backlog", event
            self.publish(card, at, "backlog")
        if not self.batch:
            self.flush_at = None

    def serve_backlog(self, at, running):
        """A continually refilled live input must not postpone an unrelated turn.

        Drain one fixed prefix before serving any unsolicited pushes. A
        tool-free question can proceed earlier once no owner edits remain.
        Reads, corrections and whole-window digests keep their own guards.
        """
        if not isinstance(self.source, LiveInbox) and self.schedule is None:
            return False
        if self._drain_to is None:
            _, items = self._input.read_boundary()
            self._drain_to = self.admitted + len(items)
        if self.admitted >= self._drain_to:
            self._backlog_delivery(at)
        # Tool-free questions are independent of unrelated rows. A group
        # selection also checks its own versions and grants on both sides.
        # The dispatcher may commit any active job and take exactly one head
        # before it must get a new boundary. Keep edits and options in order.
        jobs = list(running)
        if self.pending:
            jobs.append(self.pending[0][2])
        if not jobs or any(type(job) not in (QuestionJob, GroupPick) for job in jobs):
            return False
        _, items = self._input.read_boundary()
        return not any(e.source in ("control", "chat") for e in items)

    def flush(self, at):
        self._drain_to = None
        self._stage_urgent()
        super().flush(at)
        self.state.proofs.flush(self, at)
        if self._conversation:
            self._conversation.flush(self)
        elif pair := self._available():
            job, start, reply = self._reserved[pair]
            if not self.pending_question_change(job):
                del self._reserved[pair]
                if not self._ordinary.obsolete(job):
                    self._commit_question(job, start, self._input.clock(), reply)

    def _quiet(self, event):
        return self.work is not None and self.work.quiet(event)

    def hold_rule_card(self, event, card):
        if event.source == "inbox" and (event.assigned and event.lookup_only or self._quiet(event)):
            return
        super().hold_rule_card(event, card)
        # Exact trusted type excludes lookup-only work and watch alerts.
        changes = self.state.changes
        if type(event) is _Urgent and (self.urgent_on_ready or changes and changes.paused
                                       and self.work and self.work.mode != "paused"):
            self._urgent_keys[card.key] = None

    def discard_queued(self, matches):
        """A resume cannot replay items suppressed while waiting for a write."""
        for key, event in list(self.batch.items()):
            if event.source == "inbox" and matches(event):
                del self.batch[key]
                self.candidates.pop(key, None)
        if not self.batch:
            self.flush_at = None
        for key in list(self.held):
            event = self.state.latest.get(("inbox", key))
            if event and matches(event):
                self.held.pop(key)

    def publish(self, card, at, route):
        if self.work and card.category == "inbox":
            live = self.state.latest.get(("inbox", card.key))
            if self._quiet(live) or (live and live.assigned and live.lookup_only):
                self.held.pop(card.key, None)
                return
        return super().publish(card, at, route)

    def _may_invalidate(self, key):
        if self.work and key in self.work.shown and self.work.mode == "paused":
            return False
        return super()._may_invalidate(key)

    def arrive(self, event):
        if self.capture and type(event) is _LiteralQuestion:
            raise ValueError("整段提问仅适用于本人实时入口，不能用旧格式录制。")
        if isinstance(event, ProofEvent):
            self.state.proofs.validate(self.source, event)
        self.admitted += 1
        if self.capture:
            if type(event) is _AnswerEdit:
                raise ValueError("指定旧答的修改仅适用于实时对话，不能用旧格式录制。")
            self.events.append(asdict(event))
            if event.recipient is not None:
                row = [self.admitted, event.recipient]
                if event.assigned:
                    if event.lookup_only:
                        row.append("urgent_lookup" if event.urgent else "lookup")
                    else:
                        row.append("urgent" if event.urgent else "assigned")
                elif event.alert_only:
                    row.append("device_alert" if event.device_alert else "alert")
                elif event.copy_only:
                    row.append("copy")
                elif getattr(event, "withheld", False):
                    row.append("withheld")
                elif getattr(event, "unverified", False):
                    row.append("unverified")
                elif getattr(event, "waiting", False):
                    row.append("unresolved" if event.waiting == "unresolved" else "waiting")
                if getattr(event, "access_since", None) is not None:
                    if not event.recipient and not getattr(event, "withheld", False):
                        row.append("restricted")
                    row.append(event.access_since)
                if (getattr(event, "obligation", None) is not None and self.state.changes
                        and event.key in self.state.changes.shown):
                    # Do not serialize hidden contents or equality fingerprints.
                    # Only compare with a reference the receiver has confirmed.
                    row.append({"delivered": self.state.changes.matches(event)})
                self._recipient_rows.append(row)
            if self.state.allow_once and type(event) is _OwnerLookup:
                self._once_rows.append(self.admitted)
        if isinstance(event, ProofEvent):
            self.state.proofs.accept(self, event)
            return
        # Only the owner thread decides whether a personal request has already
        # run. Do not re-bind an old question to newly granted permissions.
        if event.source in ("chat", "control"):
            key = event.source, event.key
            if event.seq <= self._personal.get(key, 0):
                self.out["retried_personal"] += 1
                self.state.expire(event.at)
                self.log(event.at, "skip", "已见或过期的本人输入，未再次执行")
                return
            self._personal[key] = event.seq
            self._ordinary.admit(event)
            if event.source == "chat":
                self._preview_options.pop(event.key, None)
            if self.work:
                # Direct R/F reads can finish here, before the ordinary reader.
                with self._for_turn(event):
                    action = self.work.changed(self, event)
                if action:
                    if isinstance(action, WorkIntent):
                        super().queue(action)
                    return
            elif type(event) is _WorkTurn:
                self.emit(event.at, "notice", "事项", "当前未启用事项视图，未提交。")
                return
            if event.source == "control":
                self._private_next.discard(event.key)
                with self._for_turn(event):
                    if self._handle_control(event):
                        return
                if not parse_rule(event.value) and watch_command(event.value) is None:
                    self.out["unrecognized"] += 1
        old = self.state.conflicts
        super().arrive(event)
        if self.work and event.source == "inbox":
            self.work.observe(self.state, event)
        if old != self.state.conflicts:
            self.out["conflicts"] = self.state.conflicts
            if self.attention is not None and event.source == "inbox":
                self.attention.disputed(event.key)

    def chat_job(self, event):
        return QuestionJob("chat", event.at, (event,))

    def take(self, at):
        job = super().take(at)
        self._ordinary.started(job)
        if job and self.work:
            self._serving.add(id(job))
        return job

    def prepare_request(self, job, remaining, running):
        if type(job) is GroupPick:
            self._serving.discard(id(job))
            return self._group_review.prepare(self, job, remaining, running)
        return job

    def _drop_unstarted(self, predicate):
        """Discard only queued work. Active calls always keep their usage record."""
        keep = [row for row in self.pending if not predicate(row[2])]
        if len(keep) != len(self.pending):
            self.pending[:] = keep
            heapq.heapify(self.pending)

    def _ordinary_replacement(self, question, *, selected=False):
        # Failure here must not cancel the target, grant a setting, read an
        # original or send a privileged local request to a tool-free provider.
        if question is None:
            return True
        proposed = replacement_parts(question)
        for task in proposed:
            try:
                kind, text = user_turn(task)
            except ValueError:
                return False
            # A selected draft can mention notifications in its subject.
            # Do not interpret an explicit selection as a control or a lookup.
            setting = _SETTING.match(text) if selected else _SETTING.search(text)
            if (kind != "chat" or task.startswith("/") or parse_edit(text)
                    or setting or meter_read(text) or self.read_kind(text)):
                return False
        return bool(proposed)

    def _pause_note(self, event, hint=None, before=None):
        """A read-only cursor addresses only this owner's port, even across releases."""
        if hint is not None and not self._next_turn_clear(event.key) and self._ordinary.disarm(event):
            hint = "已收到后续输入，这次不能用“确认提问”。" + self._ordinary.hint(event)
        groups = self._ordinary.pauses.get(event.key, ())
        if hint is not None and (not groups or type(event) is not _OwnerChat):
            with self._for_turn(event):
                self.emit(event.at, "notice", "待确认", hint)
            return
        ids = sorted(set().union(*groups).intersection(self._ordinary.current.get(event.key, {})))
        if hint is not None:
            choices = ()
            if len(ids) > 4:
                hint += f"本入口共 {len(ids)} 项待核对，输入“查看暂存提问”可分批查看。"
                choices = ("查看暂存提问",)
            self._conversation_note(event.at, "待确认", hint, event.seq, (), choices, event.key)
            return
        pending = [n for n in ids if before is None or n < before]
        page = tuple(pending[-4:])
        text = f"本入口共 {len(ids)} 项待核对。"
        choices = ()
        if page:
            text += "本页提问序号有 " + "、".join(map(str, page)) + "。可用“保留提问 序号”或“/撤 序号”。"
        if len(pending) > len(page):
            choices = (f"查看暂存提问 {page[0]}",)
            text += f"查看更早的提问，请输入“{choices[0]}”。"
        self._conversation_note(event.at, "暂存提问", text, event.seq, page, choices, event.key)

    def _change_question(self, event, edit):
        if edit.pin:
            n = edit.seq
            if self._ordinary.pin(event, n):
                self._conversation_note(event.at, "待确认",
                    f"提问 {n} 的答复暂不发出。可选“保留提问 {n}”或“/撤 {n}”。",
                    event.seq, (n,), (f"保留提问 {n}", f"/撤 {n}"), event.key)
            elif type(event) is _OwnerChat:
                self._conversation_note(event.at, "未更改", "本入口没有这项待答提问，或已暂存。可查看暂存提问。",
                                        event.seq, (), ("查看暂存提问",), event.key)
            else:
                self.emit(event.at, "notice", "未更改", "请从本人的普通提问入口操作。")
            return None
        if edit.keep:
            if type(event) is _OwnerChat and self._ordinary.paused(event.key, edit.seq):
                self._ordinary.release(event.key, edit.seq, single=True)
                self._conversation_note(event.at, "保留提问", f"已保留提问 {edit.seq}。已发出的答复不再重发。",
                                        event.seq, (edit.seq,), (), event.key)
            else:
                self.emit(event.at, "notice", "未更改", "没有这项待撤回的提问。")
            return None
        edit = self._ordinary.proposal(event, edit)
        if edit.fragment:
            edit = self._ordinary.splice(event, edit)
        target = self._ordinary.resolve(event, edit)
        permitted = self._ordinary_replacement(edit.replacement)
        if target is None or not permitted:
            if permitted:
                self._ordinary.offer(event, edit)
            self._pause_note(event, self._ordinary.hint(event))
            return None
        paused = self._ordinary.paused(event.key, target)
        if paused and type(event) is not _OwnerChat:
            self.emit(event.at, "notice", "未更改", "请从本人的普通提问入口操作。")
            return None
        self._ordinary.retire(event.key, target)
        self._reserved.pop((event.key, target), None)
        if self._conversation:
            self._conversation.withdraw(self, event.key, target, event.at)
        # A queued question has not consumed a request. Preserve the order
        # numbers of the other jobs when removing it from the priority heap.
        self._drop_unstarted(self._ordinary.obsolete)
        text = f"提问 {target} 已作废，原答案请勿使用。"
        if edit.replacement:
            text += f"按提问 {event.seq} 重新回答，只看新问题。"
        if paused and type(event) is _OwnerChat:
            self._conversation_note(event.at, "更正", text, event.seq, (target,), (), event.key)
        else:
            self.emit(event.at, "notice", "更正", text)
        if edit.replacement:
            return self.chat_job(replace(event, value=edit.replacement))
        return None

    def queue(self, job):
        if job.kind == "chat":
            event = job.events[0]
            selected = None
            directed = False
            if type(event) is _LiteralQuestion:
                directed = True  # Skip command parsing and start with no conversation context.
            elif type(event) is _AnswerEdit:
                allowed = self._conversation and self._ordinary_replacement(event.value, selected=True)
                if not allowed or not self._conversation.editable(event):
                    ids = self._conversation.editable_targets(event) if allowed else ()
                    text = "仅能在已开启的对话中修改本入口近期有效的普通答复。请核对所选答复和修改内容。"
                    if ids:
                        text = ("所选题号当前不可改。本入口可改的普通答复题号为 " + "、".join(map(str, ids))
                                + "。请核对答复旁的题号，输入“改答 题号 修改内容”。")
                    self._conversation_note(event.at, "未更改", text, event.seq, ids, (), event.key)
                    return
                directed, selected = True, event.request
            elif (not self._conversation and type(event) is _OwnerChat
                  and conversation_control(event.value)):
                self._conversation_note(event.at, "未提交", "当前未开启对话关联，未交给模型。",
                                        event.seq, (), (), event.key)
                return
            elif self._conversation:
                if type(event) is not _OwnerChat:
                    self.emit(event.at, "notice", "未提交", "请使用本人的普通对话入口。")
                    return
                directed, request = self._conversation.control(self, event)
                if directed:
                    if not request:
                        return
                    event, selected = request
                    job = self.chat_job(event)
            change = None if directed else parse_edit(event.value)
            if change is None and not directed and type(event) is _OwnerChat:
                page = HELD_PAGE.fullmatch(event.value)
                if page:
                    self._pause_note(event, before=int(page[1]) if page[1] else None)
                    return
                note = self._ordinary.interrupt(event)
                if note is not None:
                    self._pause_note(event, note)
                    return
            if change:
                # A correction needs the same destination as its owner's
                # turn, even when the answer being retired has not arrived.
                with self._for_turn(event):
                    job = self._change_question(event, change)
                if job is None:
                    return
            self._ordinary.remember(job.events[0])
            if self._conversation:
                job = self._conversation.prepare(self, job, selected=selected,
                          independent=bool(change) or (directed and selected is None))
        # This hint cannot grant, revoke or infer permission. Ordinary tasks
        # need no extra status message. Provider output is always labelled.
        if (job.kind == "chat" and _SETTING.search(job.events[0].value)
                and not (self._zero_chat and self.on_chat_limit == "report")):
            self.emit(job.ready, "notice", "提示",
                      "只读对话，未改设置。可用 /停 暂停、/开 全部恢复、/查 核对设置。")
        return super().queue(job)

    def report_chat_limit(self, job, at):
        if self.on_chat_limit != "report" or job.kind != "chat":
            raise RuntimeError("local model call budget exceeded")
        if isinstance(job, WorkIntent):
            self._serving.discard(id(job))
            self._ordinary.finished(job)
            self.work.current = None
            with self._for_turn(job.events[0]):
                self.work.options(self, job.events[0], at, "本轮请求额度已用完。")
            self.unanswered += 1
            return
        why = "本桌未启用普通问答。" if self._zero_chat else "本轮普通问答次数已用完。"
        text = job.events[0].value
        hint = "可用 /查 核对设置。"
        if _SETTING.search(text):
            hint = "可用 /停 暂停所有提醒，或单独说“暂停邮件提醒”。用 /查 核对设置。"
        elif not self.state.mail_allowed and self.state.allow_once:
            hint = "未读取正文。如需看一封，请单独输入“只查一次来信 关键词”。"
        self.log(at, "failure", f"第 {job.events[0].seq} 条本人输入未回答。" + why
                 + "这条输入未更改提醒。" + hint)
        self._serving.discard(id(job))
        self._ordinary.finished(job)
        self._ordinary.discard(job.events[0])
        if self._conversation:
            self._conversation.reject(self, job.events[0], at)
        self.unanswered += 1

    def format_reply(self, job, reply):
        # Link any warning to this exact job. A second owner turn may have
        # changed the setting by the time the provider finishes.
        if job.kind == "chat" and isinstance(reply.text, str):
            question = job.events[0].value
            if (re.search("提醒|消息|推送|通知|静音|勿扰|打扰|弹窗", question)
                    and not _WRITING.search(question)
                    and re.search("已|了|不再|不会再", reply.text)
                    and _CLAIM.fullmatch(reply.text.strip())):
                return replace(reply, text="这条对话没有改设置。请用 /查 核实。"
                               "如要全部暂停或恢复，请单独输入 /停 或 /开，等偏好回执。")
        return reply

    def pending_question_change(self, job):
        """Take a final queue boundary just before writing a provider reply.

        Do not hold the source lock during delivery. Anything admitted after
        this point is a later edit and gets its own correction.
        """
        if job.kind != "chat" or not isinstance(self.source, LiveInbox):
            return False
        now, pending = self.source.read_boundary()
        request = job.events[0]
        return any(e.at <= now and e.source == "chat" and e.key == request.key
                   and e.seq > request.seq and (self._conversation
                   or (type(e) is not _LiteralQuestion and parse_edit(e.value))
                   or type(e) is _OwnerChat and pause_request(e.value)) for e in pending)

    def provider_error(self, job, start, end, error):
        if type(job) is GroupPick:
            self.record_call(job, start, end, getattr(error, "usage", None), "provider_error")
            self.out["calls"][-1]["exception"] = type(error).__name__
            return self._group_review.preview(self, job)
        self._serving.discard(id(job))
        self._ordinary.finished(job)
        if isinstance(job, WorkIntent):
            self.record_call(job, start, end, getattr(error, "usage", None), "provider_error")
            self.out["calls"][-1]["exception"] = type(error).__name__
            with self._for_turn(job.events[0]):
                return self.work.finish(self, job, end, None)
        if self._ordinary.obsolete(job):
            stopped = isinstance(error, ClientStop) and isinstance(job, QuestionJob) and job.wait_cancelled()
            self.record_call(job, start, end, getattr(error, "usage", None),
                             "cancelled" if stopped else "provider_error")
            self.out["calls"][-1].update(superseded=True, exception=type(error).__name__)
            return
        if job.kind == "chat":
            self._ordinary.discard(job.events[0])
            if self._conversation:
                self._conversation.reject(self, job.events[0], end)
            stream = isinstance(error, StreamError) and not isinstance(error, (ClientStop, _ObserverError))
            transport = self._conversation and isinstance(error, (ConnectionError, TimeoutError, HTTPException))
            if self.on_chat_limit == "report" and isinstance(job, QuestionJob) and (stream or transport):
                self.record_call(job, start, end, getattr(error, "usage", None), "provider_error")
                self.out["calls"][-1]["exception"] = type(error).__name__
                self.out.setdefault("failures", []).append(dict(
                    kind=job.kind, ready=job.ready, end=end, exception=type(error).__name__,
                    status=getattr(error, "status", None)))
                self.unanswered += 1
                n = job.events[0].seq
                self._deliver(ReplyMessage(end, "failure", "回答未完成", f"提问 {n} 没有收到模型答复。",
                                           self.admitted, n, job.events[0].key))
                return
        return super().provider_error(job, start, end, error)

    def finish(self, job, start, end, reply):
        if type(job) is GroupPick:
            if not isinstance(reply, Reply):
                return self.provider_error(job, start, end, TypeError("Expected Reply"))
            self.record_call(job, start, end, reply.usage, reply.finish_reason)
            return self._group_review.preview(self, job, reply)
        self._serving.discard(id(job))
        self._ordinary.finished(job)
        if job.kind != "chat":
            return super().finish(job, start, end, reply)
        if not isinstance(reply, Reply):
            return self.provider_error(job, start, end, TypeError("Expected Reply"))
        if isinstance(job, WorkIntent):
            self.record_call(job, start, end, reply.usage, reply.finish_reason)
            with self._for_turn(job.events[0]):
                return self.work.finish(self, job, end, reply)
        if self._ordinary.obsolete(job):
            self.record_call(job, start, end, reply.usage, reply.finish_reason)
            self.out["calls"][-1]["superseded"] = True
            return
        if self._conversation and isinstance(job, ContextQuestion):
            if reply.finish_reason == "length" and self.on_chat_limit == "report":
                self.unanswered += 1
            return self._conversation.finish(self, job, start, end, reply)
        if self.on_chat_limit == "report" and reply.finish_reason == "length":
            self.record_call(job, start, end, reply.usage, reply.finish_reason)
            request = job.events[0]
            self._ordinary.discard(request)
            if self._conversation:
                self._conversation.reject(self, request, end)
            self.unanswered += 1
            self._deliver(ReplyMessage(end, "failure", "回答未完成",
                          f"提问 {request.seq} 超出单次输出长度，未交付残句。可以缩小范围后再问。", self.admitted, request.seq, request.key))
            return
        if self._conversation and reply.finish_reason not in (None, "stop"):
            self._conversation.reject(self, job.events[0], end)
        if reply.finish_reason in (None, "stop") and (not isinstance(reply.text, str)
                or not any(c.isprintable() and not c.isspace() for c in reply.text)):
            self.record_call(job, start, end, reply.usage, reply.finish_reason)
            if self._conversation:
                self._conversation.reject(self, job.events[0], end)
            self.out["invalid"] += 1
            self.log(end, "invalid", "对话答复为空，未交付")
            return
        if reply.finish_reason in (None, "stop"):
            if self._conversation:
                return self._conversation.finish(self, job, start, end, reply)
            request = job.events[0]
            if self._ordinary.paused(request.key, request.seq):
                self.record_call(job, start, end, reply.usage, reply.finish_reason)
                self._reserved[request.key, request.seq] = job, start, reply
                return
        self._reply_to = job.events[0]
        self._provider_reply = True
        try:
            return super().finish(job, start, end, reply)
        finally:
            self._provider_reply = False
            self._reply_to = None

    def _commit_question(self, job, start, at, reply):
        self._reply_to = job.events[0]
        self._provider_reply = True
        try:
            return self.commit_chat(job, start, at, self.format_reply(job, reply))
        finally:
            self._provider_reply = False
            self._reply_to = None

    def _conversation_note(self, at, label, text, seq, refs, choices, key):
        self._deliver(QuestionNotice(at, "notice", label, display_line(text), self.admitted,
                                     seq, choices, refs, key))

    @contextmanager
    def _for_turn(self, event):
        previous = self._local_route, self._reading_port
        # Reproduce the read cursor during playback without presenting a
        # replay record to a live host as an authenticated return address.
        self._reading_port = event.key if event is not None and event.source == "chat" else None
        self._local_route = None
        if (type(event) in self._local_turns
                and isinstance(self.source, LiveInbox)):
            self._local_route = event.key, event.seq
        try:
            yield
        finally:
            self._local_route, self._reading_port = previous

    def _log_turn(self, event, at, kind, text):
        if event.source not in ("chat", "control"):
            return super()._log_turn(event, at, kind, text)
        if type(event) is _LiteralQuestion and kind == "chat":
            text = display_line(text)
        with self._for_turn(event):
            super()._log_turn(event, at, kind, text)

    def log(self, at, kind, text):
        # The local reader and push routes can carry exact identifiers. They
        # need an unambiguous rendering. Keep the provider's separate,
        # flattened read-only channel and the private raw capture unchanged.
        if kind in {"push", "answer", "preview"} and not self._provider_reply:
            text = display_line(text)
        super().log(at, kind, text)

    def emit(self, at, kind, label, text):
        if kind == "screen" and self._input is not None:
            # A stale screenshot is informational. Do not narrate it after
            # temporary access expires or a newer command is already pending.
            now, pending = self._input.read_boundary()
            expiry = self.state.expiry
            if (expiry is not None and expiry <= now) or any(
                    event.source in {"control", "screen", "organizer"} for event in pending):
                return
        if self._provider_reply and kind == "answer":
            label = ("原问题答复，更正待确认" if self._ordinary.awaiting_selection(self._reply_to, at)
                     else "只读答复")
        if kind == "answer" and self._mail_link and self._mail_link[2]:
            new, _, old = self._mail_link
            text = f"{new} 替代 {old}，请勿再按旧要求处理。" + text
        fields = at, kind, label, "".join(c if c.isprintable() else " " for c in text), self.admitted
        if self._provider_reply and kind == "answer":
            note = ReplyMessage(*fields, self._reply_to.seq, self._reply_to.key)
        else:
            note = Message(*fields) if self._mail_link is None else MailMessage(*fields, *self._mail_link)
        self._deliver(note)

    def _write_corrections(self, at, references, text):
        self._deliver(MailCorrections(at, "push", "更正", text, self.admitted, references))
        for ref in references:
            self.work.ack(self.state, (ref, "unavailable", None), None)

    def _next_turn_clear(self, key):
        # Keep the same observation in live operation, capture and playback.
        _, pending = self._input.read_boundary()
        return not any(e.key == key and e.source in ("chat", "control") for e in pending)

    def offer_work(self, at, request, text, choices, *, label="事项建议"):
        """Offer local commands for explicit input. Never cache or auto-submit the menu."""
        text += " 可输入 " + "、".join(choices) + "。"
        self._deliver(WorkOptions(at, "notice", label, text, self.admitted, request, choices))

    def _deliver(self, note):
        self._confirmations.before_write()
        kind = note.kind
        # Route the live write only. Preserve the existing raw capture and replay
        # schema, which cannot authenticate a live port from an input file.
        local = self._local_types.get(type(note))
        if self._local_route is not None and local and kind in ("chat", "answer", "notice", "control"):
            key, seq = self._local_route
            visible = local(**vars(note), owner_key=key, input_seq=seq)
            with self._for_turn(None):
                accepted = self.receiver(visible)
        else:
            accepted = self.receiver(note)
        self._confirmations.accept(kind, accepted, live=isinstance(self.source, LiveInbox))
        if kind == "answer" and self._provider_reply:
            self._ordinary.written(self._reply_to)
        if self.work:
            generation = self.work.ack(self.state, self._mail_link, self._reading_port)
            if kind == "answer" and generation is not None:
                self.seen.add(generation)
        if self.capture:
            origin = getattr(self._input, "origin", None)
            if self.schedule is not None:
                done = self.schedule.acknowledged()
            else:
                done = time.perf_counter_ns() - origin if origin is not None else None
            self.writes.append(dict(asdict(note), printed_ns=done))

    def run(self, model=stub, *, max_calls=20):
        """Return delivery counts, excluding raw messages, prompts and engine internals."""
        if type(max_calls) is not int or not 0 <= max_calls <= 10000:
            raise ValueError("请求上限须为 0 至 10000 的整数")
        self._zero_chat = max_calls == 0
        source = self.source
        if isinstance(source, ReplayInput):
            if source.index:
                raise ValueError("只接受尚未开始的回放")
            # A verified capture can contain retries or same-version disputes
            # exactly as they reached the live port. Reproduce their rejection
            # in the engine. Hand-authored scripts must still fail preflight.
            from .schedule import Playback
            if not (type(source) is Playback and self.capture and model is None and max_calls == 0):
                check_script(source.events)
            result = dispatch(source, model, self, max_calls=max_calls)
            complete = source.index == len(source.events) == self.admitted
        elif isinstance(source, LiveInbox):
            result = source.run(model, self, max_calls=max_calls)
            complete = result["ingress"]["complete"] and result["ingress"]["consumed"] == self.admitted
        else:
            raise TypeError("run 需要 LiveInbox 或 ReplayInput")
        if not complete or result["invalid"] or result["dropped"] or self.held or self.reads or self._questions:
            raise RuntimeError("本轮有未交付输入或回答，请核对终端和来源")
        if self.state.changes is not None and self.state.changes.pending:
            raise RuntimeError("本轮有尚未处理的来信更正")
        if self.state.proofs.pending is not None:
            raise RuntimeError("本轮有尚未处理的本机校验")
        return self.summary()

    def usage(self):
        """Count all started calls, including superseded requests.

        Partial streams often have no usage. A subtotal must never masquerade
        as a complete bill. No prompts or answers are exposed by this method.
        """
        calls = self.out["calls"]
        known = [c["usage"] for c in calls if isinstance(c.get("usage"), (tuple, list))
                 and len(c["usage"]) == 2 and all(type(t) is int and t >= 0 for t in c["usage"])]
        incoming = sum(a for a, _ in known)
        outgoing = sum(b for _, b in known)
        missing = len(calls) - len(known)
        return dict(calls=len(calls), cancelled=sum(c.get("finish_reason") == "cancelled" for c in calls),
                    unknown=missing, known_input=incoming, known_output=outgoing,
                    total=None if missing else incoming + outgoing)

    def confirmation_status(self):
        """Last owner-side counts. Pending writes are already visible locally."""
        book = self._confirmations
        return dict(confirmed=sum(self.deliveries.values()), pending=len(book.pending),
                    failed=book.failed)

    def summary(self):
        """Confirmed receiver writes, by category. No claim that the user read them."""
        result = dict(received=self.admitted, alerts=self.deliveries.get("push", 0),
                    answers=self.deliveries.get("answer", 0), calls=len(self.out["calls"]),
                    conflicts=self.out["conflicts"], unrecognized=self.out["unrecognized"],
                    retried_personal=self.out["retried_personal"], visible=sum(self.deliveries.values()),
                    by_kind=self.deliveries.copy())
        if self._ordinary.retired:
            result["superseded"] = len(self._ordinary.retired)
        if self.on_chat_limit == "report":
            result["unanswered"] = self.unanswered
        if self._conversation:
            result.update(self._conversation.summary())
        if self._reserved:
            result["held"] = len(self._reserved)
        return result
