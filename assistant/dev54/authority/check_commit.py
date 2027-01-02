"""Scheduled, live SDK inputs with an explicit gap between preparation and display.

No model or worker. The synthetic host changes the same fact in the same phase
in both modes. A visible receiver call is the only proof of a displayed message.
"""
import argparse
from contextlib import contextmanager
from dataclasses import asdict, replace
import json

from eventlab import replay
from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.owner import OwnerInput
from eventlab.session import Session


class Inbox(AssignmentInbox):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.steps and (deadline is None or self.steps[0][0] <= deadline):
            self.now, callback = self.steps.pop(0)
            callback()
        elif deadline is not None:
            self.now = max(self.now, deadline)
        else:
            self.close()


def run(case, guarded, count=3):
    original = Assignment(1, "owner", "active", "请确认这批配件。", read=True,
                          push=True, invalidate=True)
    closed = Assignment(2, "other", "active", "与本人无关的安排", invalidate=True)
    rows = {str(i): original for i in range(1, count + 1)}
    notes, trace = [], []
    inbox = Inbox("owner", {"office": rows.get})
    port = inbox.tasks("office")
    user = OwnerInput(inbox)
    phase = []

    def mutate():
        if phase or inbox.now < 300:
            return
        phase.append(case)
        trace.append(["prepare", inbox.now])
        if case in ("return", "delayed", "new", "after"):
            rows["1"] = replace(original, revision=3, text="请确认更新后的清单。" if case=="new" else original.text)
        elif case == "revoked":
            rows["1"] = replace(closed, revision=3, invalidate=False)
        elif case == "interrupt":
            user.work(3, "暂停事项提醒")
            inbox.steps.append((420, lambda: user.work(4, "恢复全部事项提醒")))
            return
        elif case == "urgent":
            rows["u"] = replace(original, text="请立即关阀。", urgent=True)
            port.notify("u")
            return
        elif case == "stable":
            return
        else:
            raise ValueError(case)
        trace.append(["changed", inbox.now, rows["1"].revision])
        if case == "delayed":
            inbox.steps.append((370, lambda: port.notify("1")))
        else:
            port.notify("1")

    @contextmanager
    def commit():
        if case != "after":
            mutate()
        yield
        if case == "after":
            mutate()

    def receive(note):
        correction = note.kind == "push" and note.label == "更正"
        if correction and not guarded and case != "after":
            mutate()
        notes.append(asdict(note))
        trace.append(["visible", inbox.now, note.kind, note.text])
        if correction and not guarded and case == "after":
            mutate()
        return True

    options = dict(mail_commit=commit) if guarded else {}
    app = Session(inbox, work="local", window=20, receiver=receive,
                  capture=True, track_mail=True, group_resume=True, **options)
    for key in rows:
        port.notify(key)

    def transfer():
        for key in list(rows):
            rows[key] = closed
            port.notify(key)

    inbox.steps = [(100, lambda: user.work(1, "暂停事项提醒")), (160, transfer),
                   (300, lambda: user.work(2, "恢复全部事项提醒"))]
    result = app.run(None, max_calls=0)
    assert replay.verify(*replay.snapshot(app)) == result
    out = [n for n in notes if n["kind"] == "push"]
    stops = [n for n in out if n["label"] == "更正"]
    withdrawn = [ref for n in stops for ref in n.get("references", [n.get("reference")])]
    fresh = [n["text"] for n in out if n["at"] >= 300 and n["label"] != "更正"]
    assert len(phase)==1 and not any("与本人无关" in n["text"] for n in notes)
    return dict(case=case, guarded=guarded, size=count, withdrawn=withdrawn, fresh=fresh,
                trace=trace, output=notes, replay=True)


def check(r):
    c, size = r["case"], r["size"]
    expected = [f"R{i}" for i in range(1, size+1)]
    if c in ("return", "new", "delayed", "revoked"):
        expected = expected[1:]
    assert sorted(r["withdrawn"]) == sorted(expected), (c,r["withdrawn"],expected)
    assert len(r["fresh"]) == int(c in ("new", "after", "urgent")), (c,r["fresh"])
    if c == "new":
        assert "更新后的清单" in r["fresh"][0]
    if c == "urgent":
        assert "立即关阀" in r["fresh"][0]
    if c == "interrupt":
        assert all(n["at"] >= 420 for n in r["output"] if n["label"] == "更正")
    assert all(r["replay"] for _ in (0,))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--legacy", action="store_true")
    opt = parser.parse_args()
    tests = ("return", "delayed", "revoked", "new", "stable", "interrupt", "urgent", "after")
    trials = [run(c, not opt.legacy, n) for n in (1, 3) for c in tests]
    for row in trials:
        try:
            check(row)
            row["joint"] = True
        except AssertionError as exc:
            row["joint"] = False
            row["difference"] = str(exc)
    print(json.dumps(trials, ensure_ascii=False))
    if not opt.legacy:
        assert all(row["joint"] for row in trials)
