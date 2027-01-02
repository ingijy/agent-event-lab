"""Check prior references after confirmed delivery and schedule changes."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path
import json
import runpy
from queue import Queue
from eventlab.hub import EventHub, Feed
from eventlab.session import OwnerInput, Session

demo = runpy.run_path(str(Path(__file__).with_name("calendar_demo.py")))


def check(route):
    calendar = demo["Calendar"]()
    def permit(person, key, version, purpose):
        return (person == "u1" and calendar.current[key].revision == version
                and purpose in ("push", "read", "invalidate"))

    box = EventHub("u1", {"calendar": Feed(calendar.get, permit)})
    port = box.port("calendar")
    owner = OwnerInput(box)
    inbox = Queue()
    trace = []

    def receive(note):
        trace.append(dict(at=box.clock(), delivered=asdict(note)))
        inbox.put(note)
        return True

    def send(change):
        trace.append(dict(at=box.clock(), input=asdict(change)))
        key = calendar.update(change)
        if route == "notify":
            port.notify(key)
        else:
            port.refresh([key])
        return inbox.get(timeout=4).reference

    def ask(seq, ref):
        trace.append(dict(at=box.clock(), lookup=ref))
        owner.work(seq, ref)
        inbox.get(timeout=4)

    first = demo["Meeting"]("Agenda+19@test.invalid", 1, "3月8日 12:30", "审片", ("u1",))
    app = Session(box, work="local", track_mail=True, receiver=receive)
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(app.run, None, max_calls=0)
        try:
            old = send(first)
            moved = send(replace(first, revision=2, start="3月8日 16:15"))
            current = send(replace(first, revision=3))
            ask(1, moved)
            ask(2, old)
            send(replace(first, revision=4, cancelled=True))
            ask(3, current)
        finally:
            box.close()
        summary = running.result(5)
    return dict(route=route, trace=trace, calls=summary["calls"])


def main():
    delivery = []
    for route in ("notify", "refresh"):
        case = check(route)
        notes = [item["delivered"] for item in case["trace"] if "delivered" in item]
        assert case["calls"] == 0 and len(notes) == 7
        assert [r["reference"] for r in notes[:3]] == ["R1", "R2", "R3"]
        assert all(stamp in n["text"] for n, stamp in zip(notes, ("12:30", "16:15", "12:30")))
        assert notes[5]["reference"]=="R3" and notes[5]["mail_status"]=="unavailable"
        assert all("审片" not in n["text"] and "12:30" not in n["text"] and "16:15" not in n["text"]
                   for n in notes[3:])
        delivery.append([(n["kind"], n.get("mail_status"), n.get("reference"), n["text"]) for n in notes])
    assert delivery[0] == delivery[1]
    print(json.dumps(delivery, ensure_ascii=False))


if __name__ == "__main__":
    main()
