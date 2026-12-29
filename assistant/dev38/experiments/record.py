"""Per-attempt evidence, including failures that prevent a replay from returning."""
import hashlib
import json
import threading
import time
from dataclasses import asdict, replace


def recorded_job(job, attempt):
    """Keep old observations reproducible without restoring their defaults."""
    mode = attempt.get("key_format", "source")
    if mode not in ("source", "local-v1"):
        raise ValueError("unknown observation key format")
    return replace(job, legacy_keys=mode == "source")


def fingerprint(value):
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def write_line(stream, **entry):
    stream.write(json.dumps(entry, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")
    stream.flush()


class Meter:
    """One meter per replay, including the entered-but-failed calls. No retries."""
    def __init__(self, provider, *, chunks=False):
        self.provider = provider
        self.chunks = chunks
        self.lock = threading.Lock()
        self.active = self.peak = 0
        self.calls = []
        self.origin = time.perf_counter_ns()

    def stamp(self):
        return round((time.perf_counter_ns() - self.origin) / 1e6, 3)

    def __call__(self, job, *, ticket=None):
        row = dict(kind=job.kind, ready=job.ready, keys=[e.key for e in job.events],
                   key_format="source" if job.legacy_keys else "local-v1",
                   input_sha256=fingerprint(job.messages()))
        if ticket is not None:
            row["ticket"] = ticket
        if job.kind == "event":
            row["schema_sha256"] = fingerprint(job.response_schema())
        with self.lock:
            self.active += 1
            self.peak = max(self.active, self.peak)
            row["start_ms"] = self.stamp()
            self.calls.append(row)
        try:
            if self.chunks:
                row["chunks"] = []
                def observe(part):
                    row["chunks"].append((self.stamp(), part))

                result = self.provider(job, on_content=observe)
            else:
                result = self.provider(job)
            row.update(asdict(result))
            return result
        except Exception as exc:
            row.update(error=type(exc).__name__, usage=getattr(exc, "usage", None))
            raise
        finally:
            with self.lock:
                row["end_ms"] = self.stamp()
                self.active -= 1

    def evidence(self):
        return dict(attempts=self.calls, peak_client=self.peak, elapsed_ms=self.stamp())


def cost(attempts):
    known = [a["usage"] for a in attempts if a.get("usage") is not None]
    prompt = sum(a[0] for a in known)
    generated = sum(a[1] for a in known)
    return dict(calls=len(attempts), missing=len(attempts) - len(known),
                prompt=prompt, generated=generated, known=prompt + generated,
                failed=sum("error" in a for a in attempts))
