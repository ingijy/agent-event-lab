"""A content-free decision for a previously acknowledged instruction.

A subject is a stable, source-scoped handle for one authenticated owner. A
reference is the local number the receiver actually acknowledged. Neither a
matching body nor a time neighbour establishes identity. This function cannot
resolve a source or grant permission. It can be used without a session.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Receipt:
    subject: str
    revision: int
    number: int

    def __post_init__(self):
        if (type(self.subject) is not str or not self.subject.strip() or
                any(type(i) is not int or i < 1 for i in (self.revision, self.number))):
            raise ValueError("须提供已绑定的事项、来源顺序和实际收件号")


def review_change(receipt, subject, revision, *, enabled, retired, authorized=None):
    """Return a decision, never a message. All facts must refer to this revision.

    Only a trusted, final observation that the old action no longer applies
    qualifies. A muted channel, a read failure or a missing row cannot prove
    that. Omit authorized for a cheap pre-check before consulting the source.
    """
    if receipt is None:
        return "unseen"
    if type(receipt) is not Receipt or type(subject) is not str or subject != receipt.subject:
        return "unrelated"
    if type(revision) is not int or revision <= receipt.revision:
        return "unchanged"
    if enabled is not True:
        return "silent"
    if retired is not True:
        return "unconfirmed"
    if authorized is None:
        return "check"
    return "correct" if authorized is True else "blocked"
