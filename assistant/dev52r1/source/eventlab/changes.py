"""Optional delivery receipts for one trusted, versioned personal inbox.

The adapter supplies stable subject keys and increasing source revisions. This
component stores no bodies. It cannot decide whether a task was cancelled.
"""
from collections import OrderedDict

from .receipts import Receipt, review_change


class MailChanges:
    def __init__(self, window):
        self.delay = max(1, window // 2)
        self.shown = {}               # source-local subject -> visible R number
        self._written = {}            # last acknowledged task sequence, no grant or body
        self._facts = {}              # one comparison token per delivered action
        self.pending = OrderedDict()  # first due time, in admission order
        self._deferred = set()        # shown, but no timer or grant survives a refusal
        self.paused = {}              # changed during a work pause, no authority retained
        self.started = False          # has this resume already delivered a first correction?

    def hold(self, key, revision):
        """Stop the timer, retaining only the instruction that reached the owner."""
        self.pending.pop(key, None)
        self.paused[key] = Receipt(key, revision, self.shown[key])

    def transition(self, shown, state, at, *, resume):
        self.started = False
        # A change may still be inside the ordinary coalescing window.
        for key in self._deferred.intersection(shown):
            self.forget(key)  # never retry a previous refusal on resume
        for key in list(self.pending):
            if key in shown:
                self.hold(key, shown[key])
        if not resume:
            return ()
        replacements = []
        for key in reversed(list(self.paused)):
            receipt = self.paused[key]
            current = state.latest.get(("inbox", key))
            if (current is None or key in state._disputed or
                    self.shown.get(key) != receipt.number or shown.get(key) != receipt.revision or
                    current.seq <= receipt.revision or not state.delivery_allowed(key)):
                self.paused.pop(key)
                continue
            # Only a change to a delivered action can qualify. A matching
            # return already removed its pending correction in continuing().
            # An item first seen while paused is never replayed on resume.
            if (current.assigned and not current.lookup_only
                    and getattr(current, "obligation", None) is not None
                    and state._by_subject.get(key) not in (None, receipt.number)):
                self.paused.pop(key)
                replacements.append(key)
            elif review_change(receipt, key, current.seq, enabled=True,
                               retired=state.withdrawn(key) or current.copy_only) != "check":
                self.paused.pop(key)
                continue
            # Check each reference after user turns and urgent items. A
            # later receiver write may cover multiple permitted references.
            self.pending[key] = at
            self.pending.move_to_end(key, last=False)
        return tuple(reversed(replacements))

    def defer(self, key):
        self.pending.pop(key)
        self._deferred.add(key)

    def displayed(self, event, number):
        self.confirmed(event.key, number)
        if event.assigned:
            self._written[event.key] = event.seq
            fact = getattr(event, "obligation", None)
            if type(fact) is bytes and fact:
                self._facts[event.key] = fact

    def matches(self, event):
        """Return the sequence of the visible instruction, never a permission."""
        fact = getattr(event, "obligation", None)
        seq = self._written.get(event.key, 0)
        if seq and seq < event.seq and fact:
            if type(fact) is int:
                return seq if seq == fact else 0
            return seq if self._facts.get(event.key) == fact else 0
        return 0

    def continuing(self, event):
        """A delivered action is still applicable. Drop superseded timers."""
        if self.matches(event):
            self.paused.pop(event.key, None)
            self.pending.pop(event.key, None)
            self._deferred.discard(event.key)
            return self.shown.get(event.key)
        start = getattr(event, "access_since", None)
        if start is not None and start <= self._written.get(event.key, 0) < event.seq:
            return self.shown.get(event.key)

    def confirmed(self, key, number):
        self._facts.pop(key, None)
        self._written.pop(key, None)
        self.paused.pop(key, None)
        self._deferred.discard(key)
        self.pending.pop(key, None)
        self.shown[key] = number

    def forget(self, key):
        self._facts.pop(key, None)
        self.paused.pop(key, None)
        self._deferred.discard(key)
        self.pending.pop(key, None)
        self.shown.pop(key, None)
        self._written.pop(key, None)

    def mute(self, keep=None):
        # Opening access later must not catch up on a pending correction.
        for key in self.pending.keys() | self._deferred | self.paused.keys():
            if keep is None or not keep(key):
                self.forget(key)

    def reconsider(self, event):
        return getattr(event, "obligation", None) is not None and event.key in self._deferred

    def revised(self, key, at, *, allowed, current, replace=False, withdrawn=False, reconsider=False):
        """Only called for accepted revisions or a dispute at the latest version."""
        if key not in self.shown:
            return
        self.paused.pop(key, None)  # a new observation supersedes any restoration
        if reconsider:
            # A new complete snapshot, not a retry of the denied operation.
            self._deferred.discard(key)
        # A projected update alone cannot carry a deferred reference.
        if not allowed or (key in self._deferred and not withdrawn):
            self.forget(key)
        elif current:
            # Try the new instruction first. If no authorized write covers
            # the change, the old receipt still needs a body-free correction.
            self.pending.pop(key, None)
            if replace:
                self.pending[key] = at + self.delay
        else:
            self.pending.setdefault(key, at + self.delay)

    def deadline(self):
        return next(iter(self.pending.values()), None)

    def ready(self, at, state, *, waiting=()):
        """Peek a single notice. Only the receiver's acknowledgement consumes it."""
        while self.pending and self.deadline() <= at:
            key = next((k for k in self.pending if k not in waiting), None)
            if key is None or self.pending[key] > at:
                return None
            if not state.delivery_allowed(key) or key not in self.shown:
                self.forget(key)
                continue
            ref = self.shown[key]
            if key in state._disputed:
                why = "同一版本有冲突"
            elif key in state._by_subject and state.latest["inbox", key].copy_only:
                # Invalidation is a distinct grant. Do not include the new
                # audience, document or role in this notification.
                return key, f"来信 R{ref} 的原提醒已失效。请勿继续按原提醒处理。"
            elif state.latest["inbox", key].waiting:
                return key, f"事项 R{ref} 的原提醒暂时不能作为依据。请核实最新安排。"
            elif key not in state._by_subject:
                why = "已撤回或不再直接提到你"
            elif state.latest["inbox", key].assigned:
                return key, f"事项 R{ref} 已变化，请勿继续按原提醒处理。"
            else:
                self.pending.pop(key)
                continue
            return key, f"来信 R{ref} {why}，先前原文不能再作为依据。请向来源核实。"
        return None
