"""One host-owned process adapter. No command, file path or message input.

The only two tasks are the bundled proofs. Repeating a task in this session
repeats the same revision. A new independent trial needs a new session.
"""
from dataclasses import asdict, dataclass

from .domain import RULES
from .ingress import LiveInbox
from .proof import _PROOFS, run_check
from .schedule import Playback


@dataclass(frozen=True, slots=True)
class ProofEvent:
    """Isolated replay data. No free-form text, addressee or control fields."""
    at: int
    source: str
    key: str
    seq: int
    code: int
    recipient = None

    def __post_init__(self):
        if (type(self.at) is not int or self.at < 0
                or type(self.source) is not str or self.source != "process"
                or type(self.seq) is not int or self.seq != 1
                or type(self.code) is not int or type(self.key) is not str
                or (self.key, self.code) not in {(p[1], p[2]) for p in _PROOFS.values()}):
            raise ValueError("校样、版本或退出码不符")

    @property
    def value(self):
        return _PROOFS[self.code == 0][4]


class _ObservedProof(ProofEvent):
    """Live provenance, absent from JSON. Only the trusted adapter creates it."""
    __slots__ = ()


class _RecordedProof(ProofEvent):
    """Only the isolated audit reconstructs this tag. Never a live offer."""
    __slots__ = ()


def post_check(box: LiveInbox, valid: bool, *, timeout=1.0) -> ProofEvent:
    """Run a fixed proof outside the dispatcher, then wait only for admission.

    True selects the complete sample, False the missing-page sample. Neither
    command nor exit status comes from a message. Existing run_check verifies
    the actual exit code, stdout and stderr before returning.
    """
    if not isinstance(box, LiveInbox):
        raise TypeError("须绑定本机会话的 LiveInbox")
    if type(valid) is not bool:
        raise TypeError("valid must be a bool")
    if type(timeout) not in (float, int) or not 0 <= timeout <= 120:
        raise ValueError("invalid producer timeout")
    result = run_check(valid)
    admitted = box._admit(_ObservedProof(box.clock(), "process", result["key"],
                                         result["seq"], result["code"]), timeout)
    return ProofEvent(**asdict(admitted))  # A caller gets data, not the live tag.


class Proofs:
    """Consumer-owned, bounded by the two fixed task keys. Never creates mail."""
    def __init__(self):
        self.seen = set()
        self.pending = None
        self.status = []

    def restrict(self, categories):
        # Revocation cancels a pending failure, including a mute and resume
        # consumed together before the dispatcher gets its next flush.
        if categories != RULES["恢复全部提醒"]:
            self.pending = None

    @staticmethod
    def validate(source, event):
        live = isinstance(source, LiveInbox) and type(event) is _ObservedProof
        replay = type(source) is Playback and type(event) is _RecordedProof
        if not (live or replay):
            raise ValueError("本机校验只接受受信适配器或隔离回放")

    def accept(self, app, event):
        app.state.expire(event.at)
        if event.key in self.seen:
            status = "duplicate"
        elif event.code == 0:
            status = "passed"
        elif app.state.allowed != RULES["恢复全部提醒"]:
            status = "muted"
        else:
            self.pending = event
            status = "queued"
        self.seen.add(event.key)
        if app.capture:
            self.status.append([app.admitted, status])
        app.log(event.at, "process", status)

    def flush(self, app, at):
        if self.pending is None:
            return
        now = app._snapshot(at)  # May expire a temporary grant and cancel pending.
        if now is None or self.pending is None:
            return
        event, self.pending = self.pending, None
        text = event.value.removeprefix("@我 ") + f"（退出码 {event.code}）"
        app.emit(now, "push", "本机校验", text)
        app.out["notifications"].append(dict(at=now, key="process/" + event.key,
                                             text=text, display=text, route="process"))
