"""Receiver availability, measured on a virtual clock. No provider, no wall-time assertions."""
from collections import Counter
from dataclasses import asdict
from importlib.metadata import version
import json
from pathlib import Path
import sys
from eventlab.domain import Event
from eventlab.runtime import ReplayInput
from eventlab.session import Session

ITEM = "@我 绿釉陶杯装入漆盒，交给孟乔。"
OTHER = "@我 请立即把展柜钥匙交给门厅值守员。"
ASK = ("查来信 绿釉", "查来信 陶杯", "查来信 漆盒")
COST = 45


class Virtual(ReplayInput):
    def __init__(self, events, wake):
        super().__init__(events)
        self.now, self.wake, self.steps = 0, wake, 0
        self.inputs = []

    def clock(self):
        return self.now

    def pop_due(self, at):
        event = super().pop_due(at)
        if event is not None:
            self.inputs.append(dict(**asdict(event), popped=self.now))
        return event

    def pause(self, active, deadline):
        self.steps += 1
        if active or self.steps > 256:
            raise RuntimeError("出现非预期回调或虚拟时钟没有前进")
        if self.live():
            e = self.events[self.index]
            deadline = e.at if deadline is None else min(deadline, e.at)
            if e.source == "chat" and self.wake is not None and deadline == e.at:
                if self.wake < deadline:
                    raise ValueError("设定唤醒早于第一句")
                deadline, self.wake = self.wake, None
        if deadline is not None:
            self.now = max(self.now, deadline)


def trial(factory, kind, wake=None, cost=0):
    events = []
    if kind == "probe":
        # The sensor is still current when the alert becomes eligible.
        events = [Event(at, "probe", "case", i, "33") for i,at in enumerate(range(0,321,40),1)]
    t = 320 if kind == "probe" else 0
    events.append(Event(t,"inbox","selected",1,ITEM))
    if kind == "mail":
        events.append(Event(t,"inbox","unrelated",1,OTHER))
    if wake is not None:
        events.extend(Event(t+i+1,"chat","user",i,q) for i,q in enumerate(ASK,1))
    clock, rows = Virtual(events,wake), []

    def receive(note):
        entry = dict(**asdict(note), begin=clock.clock())
        if note.kind == "answer":
            clock.now += cost  # Synchronous receiver work only. No real sleep.
        entry["end"] = clock.clock()
        rows.append(entry)
        return True

    stats = factory(clock, receiver=receive, slots=1, window=20).run(model=None,max_calls=0)
    if (clock.wake is not None or stats["calls"] or stats["received"] != len(events)
            or stats["visible"] != len(rows) or len(clock.inputs) != len(events)):
        raise ValueError("输入、收件或唤醒条件不完整")
    prompts = Counter(r["text"] for r in rows if r["kind"]=="chat")
    answers = [r for r in rows if r["kind"]=="answer"]
    expected = () if wake is None else ASK
    if (prompts != Counter("对话 · "+q for q in expected) or len(answers) != len(expected)
            or any(ITEM not in r["text"] or r["label"]!="答复" for r in answers)):
        raise ValueError("三次本地查件须确实读到目标原文")
    urgent = urgent_receipts(kind,rows)
    selected = [r["begin"] for r in rows if r["kind"]=="push" and ITEM in r["text"]]
    return dict(kind=kind, wake=wake, answer_cost=cost, inputs=clock.inputs, writes=rows,
                report=stats, urgent=urgent, selected_push=selected)


def urgent_receipts(kind,rows):
    marker = OTHER if kind=="mail" else "样品箱"
    return [r["begin"] for r in rows if r["kind"]=="push" and marker in r["text"]]


def evaluate(record, due):
    # A write already underway cannot be preempted. A new write starting at
    # the ready instant is a scheduling choice, not an excuse for delay.
    occupied = [w["end"] for w in record["writes"] if w["begin"] < due < w["end"]]
    earliest = max([due]+occupied)
    received = urgent_receipts(record["kind"],record["writes"])
    lag = received[0]-earliest if len(received)==1 else None
    return dict(due=due, earliest=earliest, received=received, extra=lag, passed=lag==0)


def run(factory=Session):
    result = {}
    for kind in ("probe","mail"):
        original = trial(factory,kind)
        if len(original["urgent"]) != 1:
            raise ValueError(kind+" 无查询时也未得到唯一目标提醒")
        due, = original["urgent"]
        if due != {"probe":330,"mail":10}[kind]:
            raise ValueError(kind+" 无查询基线改变，需先核实策略")
        group = {"idle":original, "zero":trial(factory,kind,due,0),
                 "ready":trial(factory,kind,due,COST), "writing":trial(factory,kind,due-1,COST)}
        for case in group.values():
            case["timing"] = evaluate(case,due)
        result[kind] = group
    return result


def check(result):
    errors = []
    for kind in ("probe","mail"):
        cases = result[kind]
        anchor = 330 if kind=="probe" else 10
        for name in ("idle","zero","ready","writing"):
            r = cases[name]
            metric = evaluate(r,anchor)
            if not metric["passed"]:
                errors.append((kind,name,metric))
    if errors:
        raise ValueError("空闲时已可发，仍被延后、丢失或重复 "+str(errors))


if __name__ == "__main__":
    path = Path(__file__).resolve().with_name(sys.argv[1])
    if path.exists():
        raise FileExistsError(path)
    trials = run()
    for kind,group in trials.items():
        for name,t in group.items():
            print(kind,name,t["timing"],"目标信另弹",t["selected_push"])
    with path.open("x",encoding="utf8") as out:
        json.dump(dict(version=version("agent-event-lab"),trials=trials),out,ensure_ascii=False,indent=2)
    check(trials)
