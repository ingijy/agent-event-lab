"""Experimental per-item debounce for rule_first cards.

`rule_first` borrows hybrid's single shared flush timer. A later inbox item can
therefore be flushed before its own half-window has elapsed (for example a
paper item arriving 370 ms with window=800 is sent at 400 ms, only 30 ms later).
This separate engine keeps each screen/inbox card's own deadline. It is no
default and changes no shared scheduler code.
"""
import heapq
from itertools import count

from eventlab.runtime import Engine, simulate_engine


class RulePerItemEngine(Engine):
    def __init__(self, slots=1, window=400):
        super().__init__(method="rule_first", slots=slots, window=window)
        self.out["method"] = "rule_per_item"
        self.waits = []
        self._waits = count()

    def hold_rule_card(self, event, card):
        due = event.at + max(1, self.window // 2)
        heapq.heappush(self.waits, (due, next(self._waits), card))

    def timer(self):
        due = super().timer()
        if not self.waits:
            return due
        return self.waits[0][0] if due is None else min(due, self.waits[0][0])

    def flush(self, at):
        super().flush(at)
        while self.waits and self.waits[0][0] <= at:
            _, _, card = heapq.heappop(self.waits)
            if self.state.current(card):
                self.publish(card, at, "rule_window")
            else:
                self.log(at, "skip", "等待期内状态变化，撤下候选")


def simulate_rule_per_item(events, *, service=350, slots=1, window=400):
    return simulate_engine(events, RulePerItemEngine(slots=slots, window=window), service=service)
