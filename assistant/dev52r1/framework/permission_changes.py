"""Run with the installed SDK. One live Session per case, no user pause or read.

The clock controls arrival order only. All writes go through the real receiver.
A new right to inspect an unchanged row does not tell the user anything.
"""
from importlib.metadata import PackageNotFoundError, version
import json

from eventlab import replay
from eventlab.hub import EventHub, Feed
from eventlab.session import Session


class Timeline(EventHub):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        # Scheduler waits only. No mute, resume or other owner command.
        if self.due(self.now):
            return
        if self.steps and (deadline is None or self.steps[0][0] <= deadline):
            self.now, post = self.steps.pop(0)
            post()
        elif deadline is not None:
            self.now = max(self.now, deadline)
        else:
            self.close()


def run(name, restore_read, allow_correction):
    old, new = "闭馆前把存根送到西窗", "改派私文禁止转发"
    rows, rights, trace = {}, set(), []

    def permit(person, key, rev, purpose):
        return (person, key, rev) == ("lin", "k", rows["k"]["version"]) and purpose in rights

    box = Timeline("lin", {"desk": Feed(rows.get, permit)})
    desk = box.port("desk")

    def post(grants, moved=False):
        rights.clear()
        rights.update(grants)
        row = dict(version=2, participants=("other",), text=new) if moved else original
        rows["k"] = row
        result, = desk.notify("k")
        trace.append(dict(ms=box.clock(), version=row["version"], assignee=row["participants"][0],
                          grants=sorted(rights), intake=result.status, received=[]))

    def receive(note):
        trace[-1]["received"].append(dict(ms=note.at, kind=note.kind, label=note.label,
                                        ref=getattr(note, "reference", None), text=note.text))
        return True

    original = dict(version=1, participants=("lin",), text=old)
    read, correct = ("read",), ("invalidate",)
    both = read + correct
    box.steps = [
        (0, lambda: post(both + ("push",))),
        (100, lambda: post(correct)),
        (200, lambda: post(both if restore_read else correct)),
        (300, lambda: post(both if allow_correction else read, moved=True)),
    ]
    app = Session(box, work="local", window=20, track_mail=True, capture=True, receiver=receive)
    summary = app.run(None, max_calls=0)
    replay_ok = replay.verify(*replay.snapshot(app)) == summary
    first, lost, restored, final = (step["received"] for step in trace)
    ref = first[0]["ref"] if len(first) == 1 else None
    checks = {
        "原件确实送达": bool(ref and first[0]["kind"] == "push" and old in first[0]["text"]),
        "只改访问权不重发也不撤旧号": not lost and not restored,
        "改派后按当时授权更正同一实收号": (
            len(final) == 1 and final[0]["kind"] == "push" and final[0]["label"] == "更正"
            and final[0]["ref"] == ref and ref is not None and ref in final[0]["text"]
            if allow_correction else not final),
        "后续不带新旧正文": all(t not in n["text"] for n in lost + restored + final for t in (old, new)),
        "无未决接入或模型调用": all(s["intake"] != "unresolved" for s in trace) and summary["calls"] == 0,
        "回放一致": replay_ok,
    }
    print(json.dumps(dict(case=name, trace=trace, checks=checks), ensure_ascii=False))
    return all(checks.values())


if __name__ == "__main__":
    try:
        sdk = version("agent-event-lab")
    except PackageNotFoundError:
        sdk = "未见安装版本信息"
    print(json.dumps({"sdk": sdk, "clock": "合成毫秒", "receiver": "同步确认"}, ensure_ascii=False))
    outcomes = [run("对照，只保留更正直到改派", False, True),
                run("中途恢复查阅，改派可更正", True, True),
                run("中途恢复查阅，改派不可更正", True, False)]
    raise SystemExit(0 if all(outcomes) else 1)
