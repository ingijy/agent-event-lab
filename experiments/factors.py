"""Cross admission and grouping without changing the structured delivery path."""
from eventlab.triage import Review
from .mixed import Mixed, stream

ARMS = {"A": "local", "B": "local", "C": "filter", "D": "filter", "E": "filter"}
LIMITS = {"example": 90, "development": 800}
CHUNK_LIMITS = {"example": 48, "development": 320}


class Factor(Mixed):
    def __init__(self, arm, role, mode):
        if ARMS.get(mode) != arm:
            raise ValueError("arm and factor must agree")
        super().__init__(arm, role)
        self.mode = mode

    def arrive(self, event):
        super().arrive(event)
        if self.mode in ("A", "C", "E") and self.buffer:
            self.close_batch(event.at)

    def queue(self, job):
        if self.mode == "E" and isinstance(job, Review):
            # No fictitious call or synthetic reply. Follow the same final eligibility check.
            self.unstarted -= len(job.events)
            self.inline.extend(job.cards)
            return
        super().queue(job)


def schedule(sources):
    modes = list(ARMS)
    for name, corpus in sources.items():
        for i, sample in enumerate(corpus):
            events = stream(sample["messages"])
            for j, role in enumerate(sample["profiles"]):
                case = i*2 + j
                k = case % len(modes)
                order = modes[k:] + modes[:k]
                for mode in (reversed(order) if name == "10" else order):
                    yield name, case, ARMS[mode], role, events, mode


def chunks(sources):
    for repeat in range(2):
        for name, case, _, role, events, mode in schedule(sources):
            if mode == "B":
                reverse = (case + repeat + (name == "10")) % 2
                for arm in "DB" if reverse else "BD":
                    yield name, case, ARMS[arm], role, events, (arm, repeat)
