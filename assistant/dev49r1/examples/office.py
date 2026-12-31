"""Single-process synthetic demonstration. Only use a trusted local capture."""
import argparse
import re
from pathlib import Path

from eventlab.replay import check, save, snapshot, verify
from eventlab.session import LiveInbox, OwnerInput, Session, Source, terminal


# The office calendar owns these stable IDs and revisions. Titles are not keys.
SLOTS = {"09:00": ("am", 71, 72), "15:00": ("pm", 28, 35)}


def plan(cancel):
    yield 0, "行政部发来两场同名验收", [
        ("inbox", key, seq, "@我 印样验收，" + time)
        for time, (key, seq, _) in SLOTS.items()]
    yield 10, "", [("screen", "gate", 7, "南门"), ("probe", "case", 1, "26")]
    key, _, revision = SLOTS[cancel]
    yield 65, f"行政部撤回 {cancel} 场", [("inbox", key, revision, "该场次已撤回")]
    yield 70, "", ["集合地点在哪？"]
    yield 115, "", ["查来信 印样验收"]
    for i, (t, gate, rule) in enumerate(((150, "北门", "只提醒设备异常"),
                                         (560, "西门", "只提醒地点变更"))):
        yield t-20, "", [rule]
        yield t-10, "", ["/查"]
        yield t, f"公告改为{gate}，探头开始采样", [("screen", "gate", 8+i, gate)]
        for j, value in enumerate([32, 33] + [34]*7):
            label = "样品箱连续读到 32、33、34 ℃" if j == 2 else ""
            yield t+j*40, label, [("probe", "case", 2+i*10+j, str(value))]
        if not i:
            yield 510, "样品箱降至 28 ℃", [("probe", "case", 11, "28")]
    yield 920, "", ["探头温度正常吗？"]


class Office(LiveInbox):
    """Advance the synthetic clock only when the foreground consumer would wait."""
    now = 0

    def __init__(self, cancel, received):
        super().__init__()
        self.owner, self.seq = OwnerInput(self), 0
        self.ports = {k: Source(self, k) for k in ("inbox", "screen", "probe")}
        self.received = received
        self.steps = iter(plan(cancel))
        self.step = next(self.steps)
        self.send()

    def clock(self):
        return self.now

    def send(self):
        self.now, description, rows = self.step
        if self.now == 65:
            assert len(references(self.received)) == 2, "须先实收两条原提醒"
        if description:
            print(f"\n[合成输入 {self.now} ms] {description}", flush=True)
        for row in rows:
            if isinstance(row, str):
                self.seq += 1
                self.owner.post(self.seq, row)
            else:
                source, key, seq, value = row
                self.ports[source].post(key, seq, value)
        self.step = next(self.steps, None)
        if self.step is None:
            self.close()

    def pause(self, active, deadline):
        assert not active, "示例不应发起模型请求"
        if self.step and (deadline is None or self.step[0] <= deadline):
            self.send()
        elif deadline is not None and deadline > self.now:
            self.now = deadline
        elif self.step:
            raise RuntimeError("演示时钟无法前进")


def references(lines):
    refs = {}
    for n in lines:
        if n.kind == "push" and "印样验收" in n.text:
            time, = [t for t in SLOTS if t in n.text]
            refs[time], = re.findall(r"R[0-9]+", n.text)
    return refs


def confirm(lines, stats, cancel):
    refs = references(lines)
    other, = set(SLOTS) - {cancel}
    assert len(set(refs.values())) == 2
    assert stats["received"] == 33 and stats["visible"] == len(lines) and stats["calls"] == 0
    assert not (stats["conflicts"] or stats["unrecognized"] or stats["retried_personal"])
    pushes = [n for n in lines if n.kind == "push"]
    assert stats["alerts"] == len(pushes) == 6
    correction, = [n for n in pushes if n.label == "更正"]
    assert re.findall(r"R[0-9]+", correction.text) == [refs[cancel]]
    assert not any(s in correction.text for s in ("印样验收", "@我", *SLOTS))
    gate, remaining, device, location, sample = [n for n in lines if n.kind == "answer"]
    assert 65 < gate.at < correction.at < remaining.at and "南门" in gate.text
    assert refs[other] in remaining.text and other in remaining.text and cancel not in remaining.text
    assert "只提醒设备异常" in device.text and "只提醒地点变更" in location.text
    first, = [n for n in pushes if device.at < n.at < location.at]
    second, = [n for n in pushes if n.at > location.at]
    assert "34.0" in first.text and "西门" in second.text
    assert "34.0" in sample.text and "880 ms" in sample.text
    return refs[cancel], refs[other]


def run(cancel="09:00", directory=None):
    if not __debug__:
        raise SystemExit("请去掉 -O 以保留校验")
    lines = []

    def receive(note):
        if terminal(note) is not True:
            raise OSError("未确认写出")
        lines.append(note)
        return True

    session = Session(Office(cancel, lines), window=80, receiver=receive, capture=True, track_mail=True)
    stats = session.run(model=None, max_calls=0)
    old, valid = confirm(lines, stats, cancel)
    if directory is None:
        assert verify(*snapshot(session)) == stats
    else:
        key = save(session, directory)
        assert check(directory, expected=key) == (stats, key)
    print(f"\n核对通过。仅更正 {old}，{valid} 仍可查。两轮分别只提醒温度、地点。回放一致。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="印样验收，合成时钟、无真实设备或模型")
    parser.add_argument("--cancel", choices=SLOTS, default="09:00")
    parser.add_argument("--save", type=Path, help="新的本地目录，仅用于合成输入")
    args = parser.parse_args()
    run(args.cancel, args.save)
