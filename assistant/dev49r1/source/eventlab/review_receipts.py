"""Opt-in, short replay observer. No feedback from the ledger into scheduling."""
from .lifecycle import LifecycleLedger
from .triage import ReviewEngine


class RecordedReview(ReviewEngine):
    """Keep group receipts by revision. Chat, model decisions and delivery stay upstream."""

    def __init__(self, policy, role, slots=1, protocol="index"):
        super().__init__(policy, role, slots, protocol)
        self.ledger = LifecycleLedger()
        self._latest_receipt = {}

    def arrive(self, event):
        super().arrive(event)  # validate even the excluded revisions first
        if event.source != "group":
            return
        key = "group/" + event.key
        prior = self._latest_receipt.get(key)
        if prior and prior.disposition == "semantic_pending":
            prior.disposition = "superseded"
        card = self.state.cards.get(key)
        revision_id = None
        if card is not None:
            revision_id = self.ledger.candidate(key, card.text, event.at).id
        else:
            previous = self.ledger.current(key)
            if previous and previous.withdrawn_at is None:
                self.ledger.withdraw(previous.id, event.at, reason="superseded_by_unreviewed_edit")
        self._latest_receipt[key] = self.ledger.receive(
            event, disposition="semantic_pending", revision_id=revision_id,
            reason="awaiting_review" if card else "filtered")

    def finish(self, job, start, end, reply):
        invalid, sent = self.out["invalid"], len(self.out["notifications"])
        super().finish(job, start, end, reply)
        if job.kind != "event":
            return
        # Use the actual publication boundary, never the model's proposed selection.
        published = {n["key"] for n in self.out["notifications"][sent:]}
        for card in job.cards:
            if not self.state.current(card):
                continue
            receipt = self._latest_receipt[card.key]
            if receipt.disposition != "semantic_pending":
                continue
            if self.out["invalid"] != invalid:
                receipt.reason = "invalid"
            elif card.key in published:
                self.ledger.ready(receipt.revision_id, end)
                self.ledger.deliver(receipt.revision_id, end)
                receipt.disposition, receipt.reason = "delivered", "review"
            else:
                self.ledger.withdraw(receipt.revision_id, end, reason="declined")
                receipt.disposition, receipt.reason = "declined", "review"

    def provider_error(self, job, start, end, error):
        # Mark the affected items without turning an aborted trial into a complete one.
        for card in job.cards:
            if self.state.current(card):
                self._latest_receipt[card.key].reason = "provider_error"
        super().provider_error(job, start, end, error)
