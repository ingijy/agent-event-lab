"""Local synthetic receipts for two records sharing one title. No model calls."""
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
import json
from pathlib import Path
from queue import Queue
import sys

from eventlab.hub import EventHub
from eventlab.session import OwnerInput, Session
sys.path.insert(0, str(Path(__file__).resolve().parent))
from assignment_view import bind, visible_record


TITLE = "核对本场材料"
ROOMS = ("南楼 205 教室", "北楼 205 教室")
CASES = (
    (("陈", "吴"), (0,)),
    (("吴", "陈"), (1,)),
    (("陈", "陈"), (0, 1)),
)
ALL = frozenset({"read", "push", "invalidate"})


def sample(signed, wanted, *, reverse=False, route="notify", labeled=False):
    keys = ("opaque-187", "opaque-593")
    rows = {}
    for key, room, signer in zip(keys, ROOMS, signed):
        raw = {"rev": 1, "summary": TITLE, "location": room,
               "members": ("吴", "陈"), "signed": (signer,)}
        details = (raw["location"],) if labeled else ()
        rows[key] = visible_record(raw, *details), ALL
    box = EventHub("吴", {"desk": bind("吴", rows)})
    me, port = OwnerInput(box), box.port("desk")
    delivered, queue = [], Queue()
    phase = "push"
    def receive(note):
        item = dict(phase=phase, kind=note.kind, label=note.label,
                    ref=getattr(note, "reference", None), text=note.text)
        delivered.append(item)
        queue.put(item)
        return True
    def send(changes):
        if route == "notify":
            for key in changes:
                port.notify(key)
        else:
            port.refresh(changes)
    app = Session(box, receiver=receive, track_mail=True, work="local", window=40)
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(app.run, None, max_calls=0)
        try:
            send(keys[::-1] if reverse else keys)
            refs = [queue.get(timeout=3)["ref"] for _ in wanted]
            phase = "list"
            me.work(1, "查看待办")
            for _ in wanted:
                queue.get(timeout=3)
            for seq, ref in enumerate(refs, 2):
                phase = "reread " + ref
                me.work(seq, ref)
                queue.get(timeout=3)
            phase = "restricted"
            target = keys[wanted[0]]
            original = rows[target][0]
            rows[target] = original, frozenset({"invalidate"})
            send([target])
            me.work(seq+1, "查看待办")
            queue.get(timeout=3)
            # Removing read and push must not tell the person to stop.
            # Only then does the trusted record say the work is done.
            phase = "withdraw"
            finished = dict(original, version=2, completed_by=("陈", "吴"))
            rows[target] = finished, frozenset({"invalidate"})
            send([target])
            old = queue.get(timeout=3)["ref"]
            phase = "old " + old
            me.work(seq+2, old)
            queue.get(timeout=3)
            phase = "remaining"
            me.work(seq+3, "查看待办")
            queue.get(timeout=3)
        finally:
            box.close()
            report = job.result()
    assert report["calls"] == 0 and report["visible"] == len(delivered)
    assert all(key not in json.dumps(delivered) for key in keys)
    assert queue.empty()
    return dict(version=version("agent-event-lab"), route=route, reverse=reverse, signed=signed, labeled=labeled,
                expected=[ROOMS[i] for i in wanted], receipts=delivered)


def check(run):
    notes, expected = run["receipts"], run["expected"]
    def group(prefix):
        return [n for n in notes if n["phase"].startswith(prefix)]
    def locations(records):
        return sorted(room for n in records for room in ROOMS if room in n["text"])
    for phase in ("push", "list", "reread"):
        items = group(phase)
        assert len(items) == len(expected) and all(TITLE in n["text"] for n in items), run
        assert len(set(n["ref"] for n in items)) == len(expected)
        assert locations(items) == (sorted(expected) if run["labeled"] else [])
    for item in group("push"):
        same = [n for n in group("list")+group("reread") if n["ref"] == item["ref"]]
        assert len(same) == 2 and all(locations([n]) == locations([item]) for n in same)
    withdrawn, = group("withdraw")
    assert withdrawn["label"] == "更正" and withdrawn["kind"] == "push"
    old, = group("old")
    assert old["kind"] == "notice" and old["phase"] == "old " + withdrawn["ref"]
    assert not locations([withdrawn, old]) and all(TITLE not in n["text"] for n in (withdrawn, old))
    restricted, = group("restricted")
    assert restricted["label"] != "更正" and "请勿继续" not in restricted["text"]
    assert (TITLE in restricted["text"]) == (len(expected) == 2)
    if len(expected) == 2:
        assert restricted["ref"] != withdrawn["ref"]
    else:
        assert restricted["kind"] == "notice"
    remaining, = group("remaining")
    assert (TITLE in remaining["text"]) == (len(expected) == 2)
    if run["labeled"]:
        prior, = [n for n in group("push") if n["ref"] == withdrawn["ref"]]
        assert locations([prior]) == expected[:1]
        assert locations([remaining]) == locations([restricted]) == expected[1:]


if __name__ == "__main__":
    runs = []
    for route in ("notify", "refresh"):
        for reverse in (False, True):
            for case in CASES:
                for labeled in (False, True):
                    result = sample(*case, route=route, reverse=reverse, labeled=labeled)
                    check(result)
                    runs.append(result)
    print(json.dumps(runs, ensure_ascii=False))
