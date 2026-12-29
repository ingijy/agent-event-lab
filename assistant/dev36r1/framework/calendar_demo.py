"""One trusted calendar, decoded sightings, one writer. No external I/O."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import sys
from time import sleep

from eventlab import hub
from eventlab.hub import EventHub, Feed
from eventlab.session import Session


@dataclass(frozen=True)
class Meeting:
    uid: str
    revision: int
    start: str                     # Already formatted for this user
    title: str
    participants: tuple[str, ...]  # Trusted local identities
    instance: str | None = None    # Original occurrence ID, not the shifted time
    cancelled: bool = False

    def key(self):
        pair = json.dumps([self.uid, self.instance], separators=(",", ":"))
        return sha256(pair.encode("ascii")).hexdigest()


class Calendar:
    def __init__(self):
        self.current = {}

    def update(self, event):
        key = event.key()
        old = self.current.get(key)
        if old is not None and event.revision == old.revision and event != old:
            raise ValueError("conflicting revision, reconcile upstream before continuing")
        if old is None or event.revision > old.revision:
            self.current[key] = event  # Keep cancellation markers too.
        return key

    def get(self, key):
        event = self.current.get(key)
        if event is not None:
            return dict(version=event.revision, text=f"{event.title} {event.start}",
                        state="cancelled" if event.cancelled else "open",
                        participants=list(event.participants), completed_by=[])


def experiment(route, queued, stream):
    cal = Calendar()
    # This synthetic calendar grants u1 these three uses on every revision.
    def permit(person, key, revision, purpose):
        event = cal.current.get(key)
        return (person == "u1" and event is not None and event.revision == revision
                and purpose in ("read", "push", "invalidate"))

    box = EventHub("u1", {"calendar": Feed(cal.get, permit)})
    port = box.port("calendar")
    written, offers = [], []

    def receive(note):
        written.append(dict(ms=box.clock(), note=asdict(note)))
        return True

    def submit(label, event):
        start = box.clock()
        key = cal.update(event)
        intake = port.notify(key) if route == "notify" else port.refresh([key])
        offers.append(dict(ms=start, label=label, current=cal.current[key].revision,
                           ack=[asdict(item) for item in intake]))

    app = Session(box, work="local", track_mail=True, receiver=receive)
    with ThreadPoolExecutor(1) as pool:
        if not queued:
            run = pool.submit(app.run, None, max_calls=0)
        try:
            for label, event in stream:
                submit(label, event)
                if not queued:
                    sleep(0.2)  # Space updates to allow visible changes, not a latency test.
        finally:
            box.close()
        if queued:
            run = pool.submit(app.run, None, max_calls=0)
        summary = run.result(5)
    return dict(route=route, queued=queued, offers=offers, written=written,
                issues=[asdict(i) for i in box.issues()], calls=summary["calls"])


def main():
    assert __debug__ and sys.flags.isolated and sys.dont_write_bytecode
    assert Path(hub.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    sdk = version("agent-event-lab")
    assert sdk == "0.4.0.dev36"
    a = Meeting("排练+Q@calendar.invalid", 1, "1月6日 09:00", "合奏", ("u1",), "0106-A")
    b = replace(a, revision=2, start="1月6日 11:00")
    back = replace(a, revision=3)
    other = replace(a, instance="0113-A", start="1月13日 09:00")
    stream = [("原定", a), ("改期", b), ("改回", back), ("重投", back), ("旧改期", b),
              ("另一实例", other), ("撤会", replace(back, revision=4, cancelled=True)),
              ("撤后重投", back), ("另场改派", replace(other, revision=2, participants=("u2",))),
              ("改派后重投", other),
              ("单场", Meeting("F-22@example.invalid", 1, "2月1日 17:30", "录音", ("u1",)))]
    runs = [experiment(route, queued, stream) for route in ("notify", "refresh")
            for queued in (False, True)]
    print(json.dumps(dict(sdk=sdk, stream=[(name, asdict(e)) for name, e in stream],
                          runs=runs), ensure_ascii=False))


if __name__ == "__main__":
    main()
