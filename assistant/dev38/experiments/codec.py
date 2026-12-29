"""Explicit per-message binary choices. Never evaluate arbitrary model text."""
import json

from eventlab.triage import Review, TASK
from .mixed import Mixed, stream

CONDITIONS = (("change", "vote"), ("local", "bool"), ("filter", "vote"),
              ("change", "bool"), ("local", "vote"), ("filter", "bool"))
LIMITS = {"example": 130, "development": 1000}
CONTRACT = "每条独立判断是否应提醒。只输出等长的JSON布尔数组，按原始顺序，应提醒写true，否则写false。"


class Flags(Review):
    def messages(self):
        messages = super().messages()
        messages[0]["content"] = TASK + CONTRACT
        return messages

    def response_schema(self):
        n = len(self.cards)
        return {"type": "array", "items": {"type": "boolean"}, "minItems": n, "maxItems": n}

    def select(self, text):
        flags = json.loads(text)
        if (type(flags) is not list or len(flags) != len(self.cards)
                or any(type(x) is not bool for x in flags)):
            raise ValueError("one boolean required per message")
        return [card for flag, card in zip(flags, self.cards, strict=True) if flag]


class EncodingTrial(Mixed):
    def __init__(self, arm, role, encoding):
        if (arm, encoding) not in CONDITIONS:
            raise ValueError("unsupported comparison")
        super().__init__(arm, role)
        self.encoding = encoding

    def queue(self, job):
        if isinstance(job, Review) and self.encoding == "bool":
            job = Flags(**vars(job))
        super().queue(job)


def schedule(sources):
    for name, corpus in sources.items():
        for i, sample in enumerate(corpus):
            events = stream(sample["messages"])
            for j, role in enumerate(sample["profiles"]):
                case = 2*i+j
                order = CONDITIONS[case:] + CONDITIONS[:case]
                for arm, encoding in (order[::-1] if name == "10" else order):
                    yield name, case, arm, role, events, encoding
