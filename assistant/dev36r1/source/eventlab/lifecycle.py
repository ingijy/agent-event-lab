"""A small, versioned reminder-lifecycle ledger.

This is deliberately not a scheduler or a chat implementation.  It gives the
state machine and future semantic/delivery layers one place to answer questions
such as "was this version delivered, read or handled, and is it still current?"
without guessing from free text or conflating different items with equal text.

Callers record only facts they actually know: a new revision, a ready decision,
a delivery, or an explicit read/handled action.  Missing evidence stays missing
(``None``).  In particular, ``delivered_at`` never implies ``read_at``.

Typical caller:
    ledger = LifecycleLedger()
    ledger.receive(event, disposition="semantic_pending", reason="not a rule candidate")
    rev = ledger.candidate(card.key, card.text, at=card.start)
    ledger.ready(rev.id, at=...)
    ledger.deliver(rev.id, at=...)
    ledger.mark_read(rev.id, at=...)
"""
from collections import Counter, defaultdict
from dataclasses import dataclass


def _check_time(at, *prior):
    if type(at) is not int or at < 0 or any(t is not None and t > at for t in prior):
        raise ValueError("time must be nonnegative integral milliseconds in causal order")


@dataclass
class Receipt:
    event: object
    disposition: str = "observed"
    reason: str | None = None
    revision_id: str | None = None


@dataclass
class Revision:
    id: str
    item: str
    ordinal: int
    text: str
    observed_at: int
    ready_at: int | None = None
    delivered_at: int | None = None
    delivered_kind: str | None = None
    read_at: int | None = None
    handled_at: int | None = None
    withdrawn_at: int | None = None
    withdrawn_reason: str | None = None
    withheld_at: int | None = None
    withheld_reason: str | None = None
    released_at: int | None = None
    superseded_by: str | None = None
    superseded_at: int | None = None
    reopened: bool = False

    def status(self):
        """One coarse status; timestamps remain available for richer queries."""
        if self.withdrawn_at is not None:
            return "withdrawn"
        if self.superseded_by is not None:
            return "superseded"
        if self.withheld_at is not None:
            return "withheld"
        if self.handled_at is not None:
            return "handled"
        if self.read_at is not None:
            return "read"
        if self.delivered_at is not None:
            return "delivered_unread"
        if self.ready_at is not None:
            return "ready"
        return "candidate"

    def is_current(self):
        return self.superseded_by is None

    def check_transition(self, at):
        _check_time(at, self.observed_at, self.ready_at, self.delivered_at, self.withheld_at,
                    self.released_at, self.read_at, self.handled_at, self.withdrawn_at)


@dataclass(frozen=True)
class Delivery:
    revision_id: str
    item: str
    text: str
    at: int
    kind: str


class LifecycleLedger:
    """Keep append-only observations and explicit, per-version delivery state."""

    def __init__(self):
        self.receipts = []
        self._items = defaultdict(list)
        self._revisions = {}
        self.deliveries = []

    # -- observations: kept even when no rule candidate exists -----------------
    def receive(self, event, *, disposition="observed", reason=None, revision_id=None):
        receipt = Receipt(event, disposition, reason, revision_id)
        self.receipts.append(receipt)
        return receipt

    def pending_semantic(self):
        return [r for r in self.receipts if r.disposition == "semantic_pending"]

    # -- revisions --------------------------------------------------------------
    def candidate(self, item, text, at, *, reopened=False):
        """Append a new revision for one item and mark the previous one superseded."""
        if not isinstance(item, str) or not item:
            raise ValueError("item must be a non-empty string")
        if not isinstance(text, str) or not text:
            raise ValueError("a candidate needs text")
        current = self.current(item)
        if current is None:
            _check_time(at)
        else:
            current.check_transition(at)
        n = len(self._items[item]) + 1
        rev = Revision(id=f"{item}#{n}", item=item, ordinal=n, text=text,
                       observed_at=at, reopened=reopened)
        if current is not None:
            current.superseded_by = rev.id
            current.superseded_at = at
        self._items[item].append(rev)
        self._revisions[rev.id] = rev
        return rev

    def current(self, item):
        seq = self._items.get(item, ())
        return seq[-1] if seq else None

    def history(self, item):
        return tuple(self._items.get(item, ()))

    def _revision(self, revision_id):
        try:
            return self._revisions[revision_id]
        except KeyError as exc:
            raise ValueError(f"unknown revision: {revision_id}") from exc

    def ready(self, revision_id, at):
        rev = self._revision(revision_id)
        if rev.superseded_by is not None or rev.withdrawn_at is not None or rev.withheld_at is not None:
            raise ValueError(f"{revision_id} is not eligible to become ready")
        if rev.delivered_at is not None:
            raise ValueError(f"{revision_id} was already delivered")
        rev.check_transition(at)
        if rev.ready_at is None:
            rev.ready_at = at
        return rev

    def withhold(self, revision_id, at, reason="preference"):
        rev = self._revision(revision_id)
        if not rev.is_current() or rev.withdrawn_at is not None or rev.delivered_at is not None:
            raise ValueError(f"{revision_id} cannot be withheld now")
        rev.check_transition(at)
        if rev.withheld_at is None:
            rev.withheld_at, rev.withheld_reason = at, reason
        return rev

    def release(self, revision_id, at):
        rev = self._revision(revision_id)
        if not rev.is_current() or rev.withdrawn_at is not None or rev.withheld_at is None:
            raise ValueError(f"{revision_id} cannot be released")
        rev.check_transition(at)
        rev.released_at = at
        rev.withheld_at = rev.withheld_reason = None
        return rev

    # -- delivery and user evidence --------------------------------------------
    def _last_delivered(self, item, exclude=None):
        for rev in reversed(self._items.get(item, ())):
            if rev.id != exclude and rev.delivered_at is not None:
                return rev
        return None

    def deliver(self, revision_id, at):
        """Record one delivery of the current revision; never infer read/handled."""
        rev = self._revision(revision_id)
        if rev.superseded_by is not None:
            raise ValueError("cannot deliver a superseded revision")
        if rev.withdrawn_at is not None:
            raise ValueError("cannot deliver a withdrawn revision")
        if rev.withheld_at is not None:
            raise ValueError("cannot deliver a withheld revision")
        if rev.delivered_at is not None:
            raise ValueError("duplicate delivery of the same revision")
        rev.check_transition(at)
        previous = self._last_delivered(rev.item, exclude=rev.id)
        if previous is None:
            kind = "reopened_after_withdrawal" if rev.reopened and rev.ordinal > 1 else "initial"
        elif previous.handled_at is not None:
            kind = "reopened_after_handled"
        elif previous.withdrawn_at is not None:
            kind = "reopened_after_withdrawal"
        elif previous.read_at is not None and previous.read_at <= at:
            kind = "new_after_read"
        else:
            kind = "same_item_update"
        rev.delivered_at, rev.delivered_kind = at, kind
        delivery = Delivery(rev.id, rev.item, rev.text, at, kind)
        self.deliveries.append(delivery)
        return delivery

    def mark_read(self, revision_id, at):
        rev = self._revision(revision_id)
        # Reading is independent evidence. A late receipt can concern a past revision.
        _check_time(at, rev.delivered_at)
        if rev.delivered_at is None:
            raise ValueError("cannot read a revision before delivery")
        if rev.read_at is None:
            rev.read_at = at
        return rev

    def mark_handled(self, revision_id, at):
        rev = self._revision(revision_id)
        _check_time(at, rev.delivered_at)
        if rev.delivered_at is None:
            raise ValueError("cannot handle a revision before delivery")
        if rev.withdrawn_at is not None or rev.superseded_by is not None:
            raise ValueError("cannot handle a withdrawn or superseded revision")
        if rev.handled_at is None:
            rev.handled_at = at
        return rev

    def withdraw(self, revision_id, at, reason="cancelled"):
        rev = self._revision(revision_id)
        if not rev.is_current():
            raise ValueError("cannot withdraw a superseded revision")
        rev.check_transition(at)
        if rev.withdrawn_at is None:
            rev.withdrawn_at, rev.withdrawn_reason = at, reason
        return rev

    def expire(self, revision_id, at):
        return self.withdraw(revision_id, at, reason="expired")

    def reopen(self, item, text, at):
        return self.candidate(item, text, at, reopened=True)

    # -- queries ---------------------------------------------------------------
    def view(self, item):
        rev = self.current(item)
        if rev is None:
            return None
        return {
            "item": item, "revision_id": rev.id, "ordinal": rev.ordinal,
            "text": rev.text, "status": rev.status(),
            "delivered_at": rev.delivered_at, "delivered_kind": rev.delivered_kind,
            "read_at": rev.read_at, "handled_at": rev.handled_at,
            "withdrawn_at": rev.withdrawn_at, "withheld_at": rev.withheld_at,
            "superseded": rev.superseded_by is not None,
            "unread_after_delivery": (rev.delivered_at is not None and rev.read_at is None
                                      and rev.handled_at is None
                                      and rev.withdrawn_at is None and rev.superseded_by is None),
        }

    def counts(self):
        return dict(Counter(d.kind for d in self.deliveries))
