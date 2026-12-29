"""Keep every message. Separate segmentation from the first release time."""
from .mixed import Mixed, stream
from .yielding import inputs, OFFSETS

LIMITS = {"example": 225, "development": 253}


class Split(Mixed):
    def __init__(self, arm, role, mode):
        if arm != "local" or mode not in ("A", "B", "C"):
            raise ValueError("unexpected split condition")
        super().__init__(arm, role)
        self.mode = mode

    def arrive(self, event):
        super().arrive(event)
        if self.mode == "C" and len(self.buffer) == 4:
            self.close_batch(event.at)

    def close_batch(self, at):
        if self.mode == "B" and len(self.buffer) > 4:
            self.buffer, tail = self.buffer[:4], self.buffer[4:]
            super().close_batch(at)
            self.buffer = tail
        super().close_batch(at)


def schedule(sources):
    for name, corpus in sources.items():
        for rep in ((0, 1) if name == "example" else (0,)):
            tasks = []
            for index, example in enumerate(corpus):
                for t, offset in enumerate(OFFSETS if name == "example" else (None,)):
                    for j, role in enumerate(example["profiles"]):
                        i = 2*(index + t) + j
                        case = i + rep*2*len(OFFSETS)
                        events = (inputs(dict(offset=offset), example)
                                  if name == "example" else stream(example["messages"]))
                        order = "ABC"[i%3:] + "ABC"[:i%3]
                        for mode in order:
                            tasks.append((name, case, "local", role, events, mode))
            yield from (tasks[::-1] if rep or name == "10" else tasks)
