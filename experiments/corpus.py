"""Input-only reader. The runner never opens the expectation file."""
import hashlib
import json

from eventlab.triage import feed


def data(path):
    raw = path.read_bytes()
    doc = json.loads(raw.decode("utf-8-sig"))
    if doc["version"] != 1 or not doc["streams"]:
        raise ValueError("unsupported or empty set")
    return doc["streams"], hashlib.sha256(raw).hexdigest()


def inputs(path):
    streams, digest = data(path)
    for stream in streams:
        if set(stream) != {"profiles", "messages"}:
            raise ValueError("input contains unexpected metadata")
        roles = stream["profiles"]
        if len(roles) != 2 or len(set(roles)) != 2 or any(
                not isinstance(r, str) or not 2 <= len(r) <= 8 for r in roles):
            raise ValueError("two different, short role descriptions required")
        texts = stream["messages"]
        if not isinstance(texts, list) or not 1 <= len(texts) <= 128:
            raise ValueError("expected 1 to 128 messages")
        feed(texts)
    return streams, digest
