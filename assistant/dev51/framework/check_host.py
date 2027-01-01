"""Offline smoke test and runnable example. Run alongside host.py on the installed SDK."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
from pathlib import Path
from queue import Full
import runpy
from time import perf_counter_ns

from eventlab.facts import Feed
from eventlab.hub import EventHub
from eventlab.topics import FocusOwner, FocusSession

Host = runpy.run_path(str(Path(__file__).with_name("host.py")))["Host"]


def example():
    bodies = ["清空关注", "暂停所有提醒", "舞台灯光需要换电池。"]
    stage = {f"a{i}": dict(version=1, participants=["me"], due=0, text=text)
             for i, text in enumerate(bodies)}
    archive = {f"b{i}": dict(version=1, state="done") for i in range(50)}
    def permit(person, key, version, purpose):
        return person == "me" and version == 1 and purpose in {"read", "push", "invalidate"}
    box = EventHub("me", {"stage": Feed(stage.__getitem__, permit),
                         "archive": Feed(archive.__getitem__, permit)})
    host = Host(FocusOwner(box), "stage", "archive", capacity=50, timeout=0.05)
    receipts, turns = [], []
    def receive(note):
        receipts.append(dict(ack_ns=perf_counter_ns(), note=asdict(note)))
        return True
    app = FocusSession(box, receiver=receive)
    with ThreadPoolExecutor(max_workers=1) as pool:
        consumer = pool.submit(app.run, None, max_calls=0)
        try:
            for key in archive:
                host.ordinary(key)
            try:
                host.ordinary("missing")
            except Full:
                retry = "missing"  # remains with the caller
            else:
                raise AssertionError("queue overflow concealed")
            turns.append(host.step())
            host.ordinary(retry)
            # Only the signed-in owner callback receives personal(). Feed adapters
            # submit keys, never the record text or a function to invoke.
            for seq, key in enumerate(stage, 1):
                host.personal(seq, "关注 stage「灯光」" if seq == 1 else "关注设置", work=True)
                host.urgent(key)
            for _ in range(3):
                turns.append(host.step())  # one bounded turn per host callback
        finally:
            box.close()
        summary = consumer.result()
    assert not host.blocked and not any(host.pending().values())
    assert [len(t) for t in turns] == [16,18,18,5]
    assert all([r["lane"] for r in t[:2]] == ["owner","urgent"] for t in turns[1:])
    rows = [r for turn in turns for r in turn]
    for lane, expected in (("owner",[1,2,3]), ("urgent",list(stage)), ("ordinary",list(archive)+[retry])):
        assert [r["ref"] for r in rows if r["lane"] == lane] == expected
    assert rows[-1]["results"][0].status == "unresolved" and rows[-1]["results"][0].issue
    assert all(result.status != "unresolved" for r in rows[:-1] for result in r.get("results", ()))
    assert all(r["wait_ns"] >= 0 and r["sdk_ns"] >= 0 for r in rows)
    assert summary["received"] == 56 and summary["calls"] == 0
    assert summary["visible"] == len(receipts) == 6 and summary["alerts"] == 3
    settings = [x["note"] for x in receipts if x["note"]["label"] == "关注设置"]
    assert len(settings) == 3 and all(s["active"] == (("stage","灯光"),) for s in settings)
    pushes = [x["note"]["text"] for x in receipts if x["note"]["kind"] == "push"]
    assert all(sum(text in line for line in pushes) == 1 for text in bodies)
    assert box.status()["complete"] and not box.status()["rejected"]
    return dict(per_turn=[len(t) for t in turns], summary=summary, ingress=box.status(),
                postponed=retry, issue=asdict(rows[-1]["results"][0]),
                waits=[{k:v for k,v in r.items() if k != "results"} for r in rows if r["lane"] != "ordinary"],
                receipts=receipts)


def backpressure():
    # Intake only. Intentionally no consumer. Reserve the second seat for the owner.
    feed = Feed(lambda key: dict(version=1, state="done"), lambda *args: False)
    box = EventHub("me", {"stage":feed, "archive":feed}, capacity=2, reserve=1)
    host = Host(FocusOwner(box), "stage", "archive", capacity=3, timeout=0.05)
    for key in ("first", "second", "third"):
        host.ordinary(key)
    trace = host.step()
    assert [row["ref"] for row in trace] == ["first","second"]
    assert host.blocked["ordinary"]["error"] == "TimeoutError"
    host.personal(1, "关注设置", work=True)
    assert [r["lane"] for r in host.step()] == ["owner"]
    assert host.pending()["ordinary"] == 2
    box.close()
    assert box.status()["rejected"] == 1 and not box.status()["complete"]
    return dict(blocked=host.blocked, pending=host.pending(), ingress=box.status())


if __name__ == "__main__":
    assert __debug__
    print(json.dumps(dict(example=example(), backpressure=backpressure()), ensure_ascii=False, indent=1))
