"""A ready-to-use personal inbox for dev36. One account and one authenticated host.

Only this connector adds the wire marker to every direct body. Never apply this
formatter to an arbitrary inbox. The user's actual text may itself start with it.
"""
from dataclasses import replace
from pathlib import Path
import re
import sys

from eventlab.session import MailMessage, Session, terminal
from eventlab.replay import save, snapshot

if __package__:
    from .direct_mail import Access, DirectMail
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from direct_mail import Access, DirectMail
    finally:
        sys.path.pop(0)


def present(note):
    """Remove exactly one synthetic field before delivery, never from quoted content."""
    if not isinstance(note, MailMessage) or note.mail_status != "current":
        return note
    ref = note.reference
    if not re.fullmatch(r"R[1-9][0-9]*", ref):
        raise ValueError("未知的会话编号")
    head, marker, body = note.text.partition("@我 ")
    if note.kind == "push":
        known = head == f"来信 {ref} · "
    elif note.kind == "answer":
        known = body.endswith("」") and (
            head.endswith(f"当前来信 {ref} 原文「")
            or re.fullmatch(rf"来信 {ref} · 来信 [1-9][0-9]* 的当前原文是「", head))
    else:
        known = False
    if not known or not marker or not body:
        raise ValueError("未识别当前版本的直送标志，停止写出")
    return replace(note, text=head + body)


def shown(row):
    """Rebuild the view from an already verified wire record. No live output."""
    if "reference" not in row:
        return row
    fields = {k: row[k] for k in MailMessage.__dataclass_fields__}
    return dict(row, text=present(MailMessage(**fields)).text)


def local_view(events, info):
    """Match this synchronous demo's owner turns to the verified wire view."""
    expected = iter((i, e, kind) for i, e in enumerate(events, 1)
                    if e.source in ("chat", "control")
                    for kind in (("chat", "answer") if e.source == "chat" else ("control",)))
    view = []
    for row in info["terminal"]:
        output = shown({k: v for k, v in row.items() if k != "printed_ns"})
        if row["kind"] in ("chat", "answer", "control"):
            turn = next(expected, None)
            if not turn or turn[0] > row["admitted"] or turn[2] != row["kind"]:
                raise RuntimeError("本次实收无法对应本人输入")
            event = turn[1]
            output.update(owner_key=event.key, input_seq=event.seq)
        view.append(output)
    if next(expected, None):
        raise RuntimeError("本人操作缺少实收")
    return view


class PersonalInbox:
    """Keep the same input queue for the person, this inbox and all other sources.

    The host supplies a synchronous local lookup(key) -> Access or None.
    Bind lookup to the current login. Never populate it from incoming message
    bodies. The receiver must return exactly True after a successful write.
    """

    def __init__(self, box, lookup, *, receiver=terminal, allow_once=False, slots=1,
                 method="rule_first", window=400, capture=False):
        if not callable(receiver):
            raise TypeError("需要确认收件的函数")
        self._delivery = DirectMail(box, lookup)

        def write(note):
            return receiver(present(note))

        self._session = Session(box, method, slots=slots, receiver=write,
                                check_mail=self._delivery.check, allow_once=allow_once,
                                track_mail=True, capture=capture, window=window)

    def deliver(self, key, seq, *, direct, body, issued=None, timeout=1.0):
        return self._delivery.deliver(key, seq, direct=direct, body=body, issued=issued, timeout=timeout)

    def run(self, model=None, *, max_calls=0):
        return self._session.run(model, max_calls=max_calls)

    def snapshot(self):
        """Synthetic fixtures only. The wire copy includes muted personal originals."""
        return snapshot(self._session)

    def save(self, directory):
        """Write a verified synthetic wire capture to a new local directory."""
        return save(self._session, directory)
