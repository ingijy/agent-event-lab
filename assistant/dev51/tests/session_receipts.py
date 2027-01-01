"""Offline Session regression. Cases adapted from receipt/撤销新题 and receipt/switches.py."""
from argparse import ArgumentParser
from collections import Counter
from itertools import combinations, product
import json

from eventlab.domain import Event
from eventlab.runtime import ReplayInput
from eventlab.session import Session

N, E, S, W, C = "北门", "东门", "南门", "西门", "取消"
STEP = 2400
LABEL = {"push": "提醒", "answer": "答复", "chat": "提问", "control": "偏好"}
MEANING = {"集合地点为" + v: v for v in (N, E, S, W)}
MEANING["原集合安排已取消，新地点尚未确认"] = C


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


class Clock(ReplayInput):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        require(not active, "不应有后台调用")
        times = [deadline] if deadline is not None else []
        if self.live():
            times.append(self.events[self.index].at)
        if times:
            require(min(times) > self.now, "模拟时钟未前进")
            self.now = min(times)


def receive(events):
    source = Clock(events)
    lines = []

    def write(note):
        require(note.kind in LABEL and LABEL[note.kind] == note.label, note)
        require(note.at == source.clock() and 0 < note.admitted == source.index <= len(events), note)
        if note.kind in ("push", "answer"):
            require(note.text.removesuffix("。") in MEANING, note)
        else:
            event = events[note.admitted - 1]
            prefix = "对话 · " if note.kind == "chat" else "规则已生效 · "
            require(event.source == note.kind and note.text == prefix + event.value, note)
        lines.append(note)
        return True

    report = Session(source, method="rule_first", receiver=write).run(None, max_calls=0)
    counts = Counter(n.kind for n in lines)
    require(report["received"] == source.index == len(events) > 0, report)
    require(report["visible"] == len(lines) and report["by_kind"] == dict(counts), report)
    require(report["alerts"] == counts["push"] and report["answers"] == counts["answer"], report)
    require(counts["chat"] == counts["answer"] == sum(e.source == "chat" for e in events), report)
    require(counts["control"] == sum(e.source == "control" for e in events), report)
    require(all(report[k] == 0 for k in ("calls","conflicts","unrecognized","retried_personal")), report)
    return [(n.at, n.kind, MEANING[n.text.removesuffix("。")])
            for n in lines if n.kind in ("push", "answer")]


def journeys():
    # Times below are multiples of 2400 ms. Explicit issued values identify retransmissions.
    def gate(t, seq, value, issued=None):
        return Event(t*STEP, "organizer", "gate", seq, value, (t if issued is None else issued)*STEP)

    def ask(t, seq=1):
        return Event(t*STEP, "chat", "manual", seq, "现在去哪个门？")

    def off(t):
        return Event(t*STEP, "control", "prefs", 1, "暂停所有提醒")

    def on(t):
        return Event(t*STEP, "control", "prefs", 2, "恢复全部提醒")

    # Original ID, inputs, expected pushes, expected replies. Six adjacent pairs.
    yield "7bcfb212a89e", [gate(0,1,E),gate(1,2,C),gate(2,2,C,1),ask(3)], [(0,E),(1,C)], [(3,C)]
    yield "38dab083b057", [gate(1,1,E,0),gate(1,2,C),gate(2,2,C,1),ask(3)], [], [(3,C)]
    yield "3159e0eeb690", [gate(0,1,W),gate(1,2,C),gate(2,1,W,0),ask(3)], [(0,W),(1,C)], [(3,C)]
    yield "195a280ef851", [gate(0,1,W),gate(1,2,C),gate(2,3,W),ask(3)], [(0,W),(1,C),(2,W)], [(3,W)]
    yield "a310b3f09d77", [gate(0,1,S),off(1),gate(3,2,C),ask(4)], [(0,S)], [(4,C)]
    yield "dd7c1f3a68de", [gate(0,1,S),off(1),on(2),gate(3,2,C),ask(4)], [(0,S),(3,C)], [(4,C)]
    yield "70504b534552", [off(0),gate(1,1,N),ask(2),on(3),gate(3,2,C),ask(4,2)], [(3,C)], [(2,N),(4,C)]
    yield "1534fe30aa88", [off(0),gate(1,1,N),on(3),gate(3,2,C),ask(4)], [], [(4,C)]
    yield "404672239292", [gate(0,1,E),gate(1,2,C),gate(2,3,W),gate(3,2,C,1),ask(4)], [(0,E),(1,C),(2,W)], [(4,W)]
    yield "851e134e84b4", [gate(0,1,E),gate(1,2,C),gate(2,3,W),gate(3,4,C),ask(4)], [(0,E),(1,C),(2,W),(3,C)], [(4,C)]
    yield "ccf48ef1489b", [gate(0,1,S),gate(1,2,N),gate(1,3,C),ask(2)], [(0,S),(1,C)], [(2,C)]
    yield "0bb2a50edfae", [gate(0,1,S),gate(1,2,C),gate(1,3,N),ask(2)], [(0,S),(1,N)], [(2,N)]


def check_journeys():
    rows = {}
    for name, events, pushes, replies in journeys():
        require(name not in rows, name)
        goal = sorted((t*STEP, k, value) for k, items in (("push",pushes), ("answer",replies))
                      for t, value in items)
        got = receive(events)
        require(len(goal) == len(got) and all(t <= u < t+2000 and (k,v) == (j,w)
                for (t,k,v), (u,j,w) in zip(goal,got)), (name, goal, got))
        rows[name] = dict(inputs=len(events), expected=goal, received=got)
    actual = Counter(k for r in rows.values() for _,k,_ in r["received"])
    require(len(rows) == 12 and sum(r["inputs"] for r in rows.values()) == 54
            and actual == {"push":22, "answer":13}, "行程或收件分母改变")
    return rows


def scenes():
    for length in range(2, 6):
        for values in product((N, E, C), repeat=length):
            if next((v for v in values if v != C), None) == E:
                continue  # mirrored first door
            for count in range(2, min(4, length)+1):
                for cuts in combinations(range(1, length), count-1):
                    edges = (0, *cuts, length)
                    yield [values[a:b] for a,b in zip(edges, edges[1:])]


def check_batches():
    total = Counter()
    for batches in scenes():
        events = []
        for at, batch in enumerate(batches):
            for value in batch:
                events.append(Event(at, "organizer", "gate", len(events)+1, value))
        got = receive(events)
        total.update(scenes=1, inputs=len(events), batches=len(batches), received=len(got))
        last = C  # No standing direction before any confirmed write.
        for at, batch in enumerate(batches):
            final = batch[-1]
            want = [] if final == last else [final]
            seen = [v for t,k,v in got if t == at and k == "push"]
            require(want == seen, (batches, at, want, seen))
            total["expected"] += len(want)
            total["cancel"] += seen.count(C)
            total["return_in_batch"] += int(final == last != C and any(v != final for v in batch))
            if seen:
                last = seen[-1]
    require(total == dict(scenes=2042, inputs=9824, batches=6011, received=3984,
                          expected=3984, cancel=877, return_in_batch=270), total)
    return dict(total)


def check():
    return dict(journeys=check_journeys(), batches=check_batches())


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--details", action="store_true")
    args = parser.parse_args()
    from importlib.metadata import distribution
    from pathlib import Path
    import eventlab
    package = distribution("agent-event-lab")
    require(package.version == "0.4.0.dev51" and Path(eventlab.__file__).resolve() ==
            package.locate_file("eventlab/__init__.py").resolve(), "请使用已安装的 dev51")
    result = check()
    if args.details:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    print("模拟行程 12/12，提醒 22/22，答复 13/13，无多发。")
    print("单一主办方 2042 场、6011 批，预期及实收均为 3984 条，含 877 次撤销，270 批改回未打扰。")
    print("会话收件通过")
