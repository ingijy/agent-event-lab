"""Move only the earliest possible start of a ready summary. Never inspect the future."""
from itertools import product
import random

from eventlab.dialogue import DialogueEngine
from eventlab.domain import Event

ORDER = "AFGGFA"
OFFSETS = (60, 280, 480, 760, 980, 1240)
PERIOD = 5000
START = 100  # leave the three producers time to start
CASES = 24


class Guard(DialogueEngine):
    """An experimental gate before admission. Input, generation and final checks are unchanged."""
    def __init__(self, arm):
        if arm not in ("A", "F", "G"):
            raise ValueError("unknown guard")
        super().__init__()
        self.arm = arm
        self.last_question = None
        self.held = None
        self.out.update(holds=[], peak_waiting=0)

    def arrive(self, event):
        if event.source == "chat":
            self.last_question = event.at
        super().arrive(event)

    def queue(self, job):
        if job.kind == "digest":
            recent = self.last_question is not None and 0 <= job.ready - self.last_question <= 500
            delay = 350 if self.arm == "F" else 700 if self.arm == "G" and recent else 0
            self.out["holds"].append(dict(ready=job.ready, recent=recent, delay=delay))
            if delay:
                # Windows are two seconds apart, and a previous hold expires in at most 700 ms.
                if self.held is not None:
                    raise RuntimeError("overlapping summary windows")
                self.held = (job.ready + delay, job)
                self._observe_depth()
                return
        super().queue(job)
        self._observe_depth()

    def _observe_depth(self):
        depth = len(self.pending) + int(self.held is not None)
        self.out["peak_waiting"] = max(self.out["peak_waiting"], depth)

    def timer(self):
        prior = super().timer()
        if self.held is None:
            return prior
        return self.held[0] if prior is None else min(prior, self.held[0])

    def flush(self, at):
        if self.held is not None and self.held[0] <= at:
            _, job = self.held
            self.held = None
            # Engine.take validates the sample revisions and the authorization epoch.
            super().queue(job)
            self._observe_depth()
        super().flush(at)


def plan(reverse):
    cases = list(product(("chat", "event"), (False, True), OFFSETS))
    random.Random(5117).shuffle(cases)
    if reverse:
        cases.reverse()
    lanes = {"probe": [], "office": [], "user": []}
    probes, office, user = lanes.values()
    locations = 0
    for i, (kind, recent, offset) in enumerate(cases):
        start = START + PERIOD * i
        for at in range(start, start + PERIOD, 40):
            probes.append(Event(at, "probe", "case", len(probes) + 1, "25"))
        for j in range(8):
            office.append(Event(start + j * 5, "group", f"post{i}-{j}", 1, f"展台进度 {i * 8 + j + 1}"))
        for at in (start + (1800 if recent else 500), start + 2320):
            user.append(Event(at, "chat", "read", len(user) + 1, "当前探头温度是多少？"))
        at = start + 2000 + offset
        if kind == "chat":
            user.append(Event(at, "chat", "math", i + 1, f"请只输出算式 {37+i} + 16 的结果，不要单位。"))
        else:
            locations += 1
            office.append(Event(at, "organizer", "gate", locations, "北门" if locations % 2 else "南门"))
    user.sort(key=lambda e: e.at)
    return cases, lanes


def planned(lanes):
    """Return the registered packets, including source time. The runtime never receives this list."""
    return sorted((e for lane in lanes.values() for e in lane), key=lambda e: e.issued)
