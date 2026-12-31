"""Eight deterministic, in-memory checks for an installed eventlab. Python 3.10+."""
from collections import Counter
from contextlib import contextmanager
import json
from threading import Lock

from eventlab.hub import EventHub, Feed
from eventlab.topics import FocusOwner, FocusSession


def exercise(cut, channel):
    lock = Lock()
    both = frozenset({"read", "push"})
    first = "方舟座次改到二排。"
    following = "方舟下场移至东厅。"
    rows = {"a": (1, first, frozenset({"read"}) if cut == "split" else both),
            "b": (1, following, both)}
    trace, writes = [], []
    armed = attempted = False
    active = None

    def get(key):
        with lock:
            version, text, _ = rows[key]
            return {"version": version, "text": text}

    def permit(person, key, version, purpose):
        with lock:
            rev, _, allowed = rows[key]
            return person == "li" and version == rev and purpose in allowed

    # Test instrumentation only. The two feed callbacks above stay read-only.
    # Make even a repeated preliminary check see read and push at different
    # instants. Freeze the split at push-only when the actual gate is reached.
    class ProbeHub(EventHub):
        def _permit(self, ref, row, purpose):
            split = (armed and not attempted and cut == "split"
                     and ref == ("room", "a") and purpose == "read")
            if split:
                with lock:
                    rows["a"] = (1, first, frozenset({"read"}))
            result = super()._permit(ref, row, purpose)
            if split:
                with lock:
                    rows["a"] = (1, first, frozenset({"push"}))
                trace.append(["split_after_read", result])
            return result

    @contextmanager
    def topic_gate(access):
        nonlocal attempted, active
        # These simulated host changes occur BEFORE the protected write.
        if access.key == "a" and not attempted:
            attempted = True
            with lock:
                if cut == "replace":
                    rows["a"] = (2, "方舟座次改到四排。", both)
                elif cut == "receiver":
                    rows["a"] = (1, first, frozenset())
        # All writers to this host snapshot use the same lock. No queue calls
        # or waits for other session actions are allowed under it.
        with lock:
            record = rows.get(access.key)
            ok = (access.person == "li" and access.source == "room" and record is not None
                  and access.version == record[0] and bool(access.purposes)
                  and access.purposes <= record[2])
            trace.append(["gate", access.key, access.version, sorted(access.purposes),
                          record[0] if record else None, sorted(record[2]) if record else [], ok])
            if not ok:
                yield False
                return
            active = access
            try:
                yield True
            finally:
                active = None

    def receive(note):
        ref = getattr(note, "reference", None)
        trace.append(["enter", note.kind, ref])
        if note.kind in ("push", "answer"):
            assert active is not None and lock.locked()
            assert active.purposes == (both if note.kind == "push" else {"read"})
            assert rows[active.key][1] in note.text
        writes.append([note.kind, note.label, ref, note.text])  # synchronous sink
        trace.append(["written", note.kind, ref])
        return True

    box = ProbeHub("li", {"room": Feed(get, permit)})
    session = FocusSession(box, receiver=receive, topic_gate=topic_gate, work="local")
    owner, port = FocusOwner(box), box.port("room")
    owner.follow(1, "room", "方舟")
    port.notify("a")
    if channel == "answer":
        owner.show(2)
    port.notify("b")  # same consumer, independent item, always a push
    box.close()
    armed = True
    report = session.run(None, max_calls=0)

    denied = cut != "normal"
    gates = [e for e in trace if e[0] == "gate"]
    assert [(e[1], e[-1]) for e in gates] == [("a", not denied), ("b", True)], trace
    assert gates[0][3] == (["push", "read"] if channel == "push" else ["read"])
    assert session.topic_declined == int(denied)
    actual = [(kind, ref) for kind, _, ref, _ in writes if kind in ("push", "answer")]
    expected = [("push", "F1")] if denied else [(channel, "F1"), ("push", "F2")]
    assert actual == expected, writes
    assert sum(first in text for _, _, _, text in writes) == int(not denied)
    assert sum(following in text for _, _, _, text in writes) == 1
    assert report["calls"] == 0 and report["visible"] == len(writes)
    assert report["by_kind"] == dict(Counter(row[0] for row in writes))
    assert session.resolve_topic(expected[-1][1]) == ("room", "b", 1)
    return dict(cut=cut, channel=channel, declined=session.topic_declined,
                trace=trace, writes=writes)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O so the receipt checks are enabled.")
    for point in ("normal", "split", "replace", "receiver"):
        for kind in ("push", "answer"):
            print(json.dumps(exercise(point, kind), ensure_ascii=False))
