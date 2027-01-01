"""Map a trusted envelope, never the message body, to a personal inbox.

One authenticated account and one authoritative version space per session.
The local lookup is supplied by the host, independently of delayed deliveries.
No account service, input file, thread or model is started by this module.
"""
from dataclasses import dataclass
from inspect import iscoroutinefunction

from eventlab.session import Source


@dataclass(frozen=True)
class Access:
    """For this account and subject, issued by the authority, not by the mail."""
    seq: int | None
    read: bool
    push: bool
    invalidate: bool = False


class DirectMail:
    """Pass check_mail=port.check to Session. Only trusted code calls deliver."""

    def __init__(self, box, lookup):
        if (not callable(lookup) or iscoroutinefunction(lookup)
                or iscoroutinefunction(lookup.__call__)):
            raise TypeError("请绑定本人信箱的本地同步查询")
        self._port = Source(box, "inbox")
        self._lookup = lookup

    def check(self, key, seq, purpose):
        if type(key) is not str or type(seq) is not int or seq < 1 or type(purpose) is not str:
            return False
        try:
            head = self._lookup(key)
        except Exception:
            return False
        if type(head) is not Access or type(head.seq) is not int or head.seq != seq:
            return False
        if purpose == "invalidate":
            return head.invalidate is True
        if purpose == "read":
            return head.read is True
        return purpose == "push" and head.read is True and head.push is True

    def deliver(self, key, seq, *, direct, body, issued=None, timeout=1.0):
        """direct is trusted recipient metadata. False withdraws any old copy.

        Supply stable keys and increasing revisions for real changes. Retries
        preserve key, revision, recipient and content. Do not build the lookup
        from this delayed feed. An accepted post means queued, never displayed.
        """
        if type(direct) is not bool:
            raise ValueError("收件人未核实，不能投递")
        if direct:
            if (type(body) is not str or not body.isprintable() or not body.strip()
                    or len(body) > 1997):
                raise ValueError("直送正文应为 1 至 1997 个可见字符")
            # The first marker belongs to the synthetic wire format. Preserve
            # the entire original, including a literal leading marker of its own.
            value = "@我 " + body
        else:
            value = "此版本未直送本人"  # Never store someone else's body.
        return self._port.post(key, seq, value, issued=issued, timeout=timeout)
