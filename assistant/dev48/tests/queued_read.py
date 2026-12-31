"""Synthetic input only. Exercise the installed Session with monotonic virtual wakeups."""
from dataclasses import asdict
from importlib.metadata import version
import json
from pathlib import Path
import sys
from eventlab.domain import Event
from eventlab.runtime import ReplayInput
from eventlab.session import Session

OLD = "@我 请把铜扣送到圆厅，交给乔弦。"
NEW = "@我 改送木片到东厢，交给周琦。"
LOOKUP = "查来信 铜扣"
LOST = "@叶舟 转交草图。"


class Virtual(ReplayInput):
    def __init__(self, events, wake, cross):
        super().__init__(events)
        self.now, self.wake, self.cross = 0, wake, cross
        self.popped, self.stalls = [], []

    def clock(self):
        return self.now

    def pop_due(self, at):
        e = super().pop_due(at)
        if e is not None:
            self.popped.append((self.index, e.at, self.now))
        return e

    def pause(self, active, deadline):
        if active:
            raise RuntimeError("unexpected model work")
        if self.live():
            t = self.events[self.index].at
            deadline = t if deadline is None else min(deadline, t)
        if deadline is not None:
            # First scheduler wake may be later than the planned input arrival.
            if self.wake is not None:
                self.stalls.append(["wake", deadline, self.wake])
                deadline, self.wake = max(deadline, self.wake), None
            self.now = max(self.now, deadline)

    def read_boundary(self):
        # Optional preemption at the final read of the shared clock, before a write.
        if self.cross and (self.index, self.now) == self.cross[:2]:
            end = self.cross[2]
            if end < self.now:
                raise ValueError("clock went backwards")
            self.stalls.append(["boundary",self.now,end])
            self.now, self.cross = end, None
        return super().read_boundary()


def run(factory=Session, *, q=2, question=LOOKUP, wake=None, cross=None, probes=0, final=LOST):
    events = [Event(0,"inbox","kit",1,OLD), Event(q,"chat","reader",1,question)]
    events.extend(Event(3,"probe","case",i+1,"21") for i in range(probes))
    events.append(Event(25,"inbox","kit",2,final))
    clock = Virtual(events, wake, cross)
    rows = []

    def receive(note):
        rows.append(dict(**asdict(note), observed=clock.clock()))
        return True

    report = factory(clock, window=20, receiver=receive, slots=1).run(model=None,max_calls=0)
    if clock.cross or clock.wake is not None or report["calls"] or report["received"] != len(events):
        raise RuntimeError("预设时序未触发或采集不完整")
    return dict(events=[asdict(e) for e in events], popped=clock.popped, stalls=clock.stalls,
                rows=rows, report=report)


CASES = {
    "early": dict(wake=9),
    "due": dict(wake=10),
    "prior": dict(q=11),
    "held": dict(q=11,cross=(1,10,11)),
    "preview": dict(wake=9,question="回查来信"),
    "lost": dict(wake=25),
    "renamed": dict(cross=(2,2,25),final=NEW),
    "seven": dict(wake=10,probes=7),
    "eight": dict(wake=10,probes=8),
}


def suite(factory=Session):
    return {name:run(factory,**params) for name,params in CASES.items()}


if __name__ == "__main__":
    out = Path(__file__).resolve().with_name(sys.argv[1])
    if out.exists():
        raise FileExistsError(out)
    result = dict(version=version("agent-event-lab"),window=20,trials=suite())
    for name,t in result["trials"].items():
        print(name,t["stalls"])
        for w in t["rows"]:
            print(w["observed"],w["admitted"],w["kind"],w["text"])
    with out.open("x",encoding="utf8") as file:
        json.dump(result,file,indent=2,ensure_ascii=False)
