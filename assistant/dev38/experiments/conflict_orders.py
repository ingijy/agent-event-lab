"""Reference only the three issued times and values, never the implementation's selected card."""
from collections import Counter
from itertools import permutations, product
import json

from eventlab.domain import Event, State

VALUES = ("南门", "北门", "东门", "西门", "取消")
TIMES = ((0, 0), (0, 5), (5, 0))


def enumerate_orders(engine=State):
    stats = {k: Counter(total=0, answer_wrong=0, card_wrong=0) for k in ("newer", "equal", "older")}
    for pair, (x, y), z, (a, b), t in product((("screen", "organizer"), ("organizer", "screen")),
                                             permutations(VALUES, 2), VALUES, TIMES, (-3, 0, 4, 5, 6)):
        relation = "newer" if t > max(a, b) else "equal" if t == max(a, b) else "older"
        if relation == "newer":
            expected = None if z == "取消" else "集合地点为"+z
        else:
            expected = "集合地点有冲突，请核实"
        answer = (expected or "地点尚未确认")+"。"
        observations = ((pair[0], x, a), (pair[0], y, b), (pair[1], z, t))
        for order in permutations(observations):
            state = engine()
            for at, (source, value, issued) in enumerate(order, 10):
                state.apply(Event(at, source, "gate", 1, value, issued))
            card = state.cards.get("gate")
            stats[relation].update(total=1, answer_wrong=state.read("place", "集合地点", 13) != answer,
                                   card_wrong=(card.text if card else None) != expected)
    return {k: dict(c) for k, c in stats.items()}


def agreement_orders(engine=State, event=Event):
    """An authority can revise itself. An equal-clock assertion by its peer remains independent."""
    totals = {}
    for issued in (50, 100, 101):
        stats = Counter(total=0, answer_wrong=0, card_wrong=0, time_wrong=0, order_sensitive_pairs=0)
        for source, (initial, changed) in product(("organizer", "screen"), permutations(VALUES, 2)):
            outcomes = []
            for order in (("organizer", "screen"), ("screen", "organizer")):
                state = engine()
                for adapter in order:
                    state.apply(event(110, adapter, "gate", 1, initial, 100))
                state.apply(event(140, source, "gate", 2, changed, issued))
                prompt = None if changed == "取消" else "集合地点为"+changed
                if issued <= 100:
                    prompt = "集合地点有冲突，请核实"
                answer = state.read("place", "集合地点", 160)
                card = state.cards.get("gate")
                body = card.text if card else None
                outcomes.append((answer, body, state.conflict_at))
                stats.update(total=1, answer_wrong=answer != (prompt or "地点尚未确认")+"。",
                             card_wrong=body != prompt, time_wrong=state.conflict_at != (100 if issued <= 100 else None))
            stats["order_sensitive_pairs"] += outcomes[0] != outcomes[1]
        totals[issued] = dict(stats)
    return totals


if __name__ == "__main__":
    print(json.dumps(dict(retry=enumerate_orders(), agreement=agreement_orders()), indent=2))
