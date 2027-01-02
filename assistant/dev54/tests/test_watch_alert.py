"""Exercise only public ingestion, receipts and the existing synthetic capture verifier."""
from concurrent.futures import ThreadPoolExecutor
from itertools import count
from queue import Queue
import unittest

from eventlab.hub import EventHub, Feed, Watch
from eventlab.replay import snapshot, verify
from eventlab.session import OwnerInput, Session


def exercise(method="rule_first"):
    watch = Watch(">", 7, "仅供知悉的水位" if method == "focus" else "岸边水位")
    text = watch.describe()
    data = {"a": {}, "b": {}}
    rights = {name: {"read", "push", "invalidate"} for name in data}

    def feed(name):
        def permit(person, key, version, purpose):
            return (person == "reader" and data[name][key]["version"] == version
                    and purpose in rights[name])
        return Feed(data[name].get, permit)

    box = EventHub("reader", {name: feed(name) for name in data}, watches={"b": watch})
    owner, seq = OwnerInput(box), count(1)
    notes, barriers, records = [], Queue(), {}
    pushes = Queue()

    def receive(note):
        if note.kind == "answer" and "所有提醒类别已开启" in note.text:
            barriers.put(True)
        elif note.kind != "chat":
            notes.append([note.kind, note.label, getattr(note, "reference", ""), note.text])
            if note.kind == "push":
                pushes.put(note.label)
        return True

    app = Session(box, receiver=receive, work="local", capture=True, track_mail=True,
                  window=12, method=method)

    expected = dict(job="提醒", alert="提醒", done="更正", clears="更正", again="提醒")

    def step(tag, submit):
        start = len(notes)
        submit()
        owner.post(next(seq), "/查")
        barriers.get(timeout=3)
        if tag in expected:
            assert pushes.get(timeout=3) == expected[tag]
        records[tag] = notes[start:]

    def send(tag, name, revision, key="shared", **row):
        data[name][key] = dict(version=revision, **row)
        step(tag, lambda: box.port(name).notify(key))

    def ask(tag, request, mail=False):
        step(tag, lambda: (owner.post if mail else owner.work)(next(seq), request))

    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(app.run, None, max_calls=0)
        try:
            send("job", "a", 1, participants=["reader"], text=text, due=0)
            send("alert", "b", 1, value=9)
            ask("both", "查看待办")
            ask("detail", "R2")
            ask("letter", "回查来信 R2", mail=True)
            send("done", "a", 2, participants=["reader"], text=text, state="done")
            ask("only-alert", "查看待办")
            send("persists", "b", 2, value=12)
            ask("still-current", "R2")
            rights["b"].remove("read")
            ask("denied", "R2")
            rights["b"].add("read")
            data["b"]["shared"] = dict(version=3, value=4)
            ask("changed-before-notify", "R2")
            step("clears", lambda: box.port("b").refresh(["shared"]))
            ask("stale", "R2")
            send("waiting", "b", 1, key="future", start=900000, value=10)
            ask("waiting-list", "查看待办")
            rights["b"].remove("push")
            send("not-sent", "b", 1, key="unshown", value=10)
            ask("no-hint", "查看待办")
            rights["b"].add("push")
            ask("pause-jobs", "暂停事项提醒")
            send("again", "b", 4, value=11)
            ask("last", "上一条")
            rights["b"].remove("invalidate")
            send("no-correction", "b", 5, value=3)
            ask("retired", "R4")
        finally:
            box.close()
        summary = running.result(timeout=3)

    events, info = snapshot(app)
    assert summary["calls"] == 0 and verify(events, info) == summary
    assert info["recipients"][0][-1] == "urgent" and info["recipients"][1][-1] == "alert"
    assert [r[2] for r in records["both"] if r[0] == "answer"] == ["R1"]
    assert records["both"][0][1] == "紧急待办"
    for stage in ("detail", "still-current", "last"):
        assert records[stage][0][1] == "监测告警", stage
    assert "监测告警" in records["letter"][0][3]
    for stage in ("only-alert", "waiting-list"):
        assert len(records[stage]) == 1 and records[stage][0][0] == "notice"
        assert "件在等待" not in records[stage][0][3]
    assert "监测告警" in records["only-alert"][0][3]
    assert "监测告警" not in records["waiting-list"][0][3]
    assert not records["not-sent"] and records["no-hint"] == records["waiting-list"]
    for stage in ("denied", "changed-before-notify", "stale", "retired"):
        assert records[stage][0][0] == "notice" and text not in str(records[stage])
        assert records[stage][0][1] == "核对"
    assert [r[1:3] for r in notes if r[0] == "push"] == [
        ["提醒", "R1"], ["提醒", "R2"], ["更正", "R1"], ["更正", "R2"], ["提醒", "R4"]]
    assert all("监测告警" in records[tag][0][3] for tag in ("alert", "again"))
    assert not records["persists"] and not records["no-correction"]


class WatchReceiptTest(unittest.TestCase):
    def test_watch_and_same_text_assignment(self):
        for method in ("rule_first", "focus"):
            with self.subTest(method=method):
                exercise(method=method)


if __name__ == "__main__":
    unittest.main()
