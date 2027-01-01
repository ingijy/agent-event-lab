"""Delay after a real local write. Compare synchronous and separate confirmations."""
from concurrent.futures import ThreadPoolExecutor, Future
from threading import Timer
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import runpy
import sys
from threading import Event
from time import perf_counter_ns, sleep

INSTALL_CHECK = "f99d3a5f5c377fd6302f1b42f23411a2cad4f892be6737c90c9e80e6a7653f3f"
WHEEL = "317e038e1ce4c10d4f9c56a136508b8ae4b6f71a7cbc8fb1db6ecc72190dc604"
TEXT = "加急，请立刻去西门接应送展车辆。"
GAP_MS = 100
DELAY_MS = 1200


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def check_release(folder):
    path = folder / "验安装.py"
    pin = sha256(path.read_bytes()).hexdigest()
    expected = {INSTALL_CHECK: WHEEL, "3cb319e68eb4668dc15533203c1508669ce7eead7f927e83e76567fdea6f77b5": "669ebabfa7445b9f7f829cb03b3cb696aeaa67a6390070b0ca519d7b7991183f"}
    require(pin in expected, "install checker mismatch")
    checker = runpy.run_path(str(path))
    require(checker["WHEEL_SHA"] == expected[pin], "wheel binding")
    with redirect_stdout(StringIO()):
        checker["verify_install"]()
    return checker["VERSION"], expected[pin]


def trial(first, delay_ms, *, written=False, slots=1):
    from eventlab import replay
    from eventlab.assignments import Assignment, AssignmentInbox
    from eventlab.session import OwnerInput, Session

    task = Assignment(1, "owner", "active", TEXT, read=True, push=True, urgent=True)
    box = AssignmentInbox("owner", {"dispatch": {"west":task}.__getitem__})
    owner, urgent = OwnerInput(box), box.tasks("dispatch")
    order = [first, "query" if first == "urgent" else "urgent"]
    ready = {k:Event() for k in order}
    inputs, writes, timers = [], [], []

    def now():
        return perf_counter_ns()-box.origin

    def receive(note):
        # The append is the actual local write. Only the return to the SDK waits.
        route = None
        if note.kind == "answer" and note.origin == ("manual",1) and "所有提醒类别已开启" in note.text:
            route = "query"
        elif (note.kind == "push" and TEXT in note.text and getattr(note,"reference",None)
              and getattr(note,"mail_status",None) == "current"):
            route = "urgent"
        record = dict(route=route, kind=note.kind, text=note.text, admitted=note.admitted,
                      origin=note.origin, reference=getattr(note,"reference",None))
        writes.append(record)
        record["write_ns"] = now()
        if route and not ready[route].is_set():
            ready[route].set()
            if route == first and written:
                from eventlab.session import Written
                confirmation = Future()

                def release():
                    remaining = (record["write_ns"] + delay_ms*1_000_000 - now())/1e9
                    if remaining > 0:
                        sleep(remaining)
                    record["confirmation_ns"] = now()
                    confirmation.set_result(True)

                timer = Timer(delay_ms/1000, release)
                timers.append(timer)
                timer.start()
                signal = Written(confirmation)
                record["return_ready_ns"] = now()
                return signal
            if route == first and delay_ms:
                sleep(delay_ms/1000)
        record["confirmation_ns"] = record["return_ready_ns"] = now()
        return True

    app = Session(box, slots=slots, receiver=receive, capture=True, track_mail=True, urgent_on_ready=True)
    # The producer never calls the receiver. It submits the second input without
    # waiting for acknowledgement or the SDK's next opportunity to poll the queue.
    with ThreadPoolExecutor(max_workers=1) as pool:
        consumer = pool.submit(app.run, None, max_calls=0)
        try:
            for index, route in enumerate(order):
                if index:
                    t = next(w["write_ns"] for w in writes if w["route"] == first)
                    sleep(max(0, (t+GAP_MS*1_000_000-now())/1e9))
                offer = now()
                if route == "query":
                    owner.post(1, "/查")
                else:
                    sync = urgent.notify("west")
                inputs.append(dict(route=route, offer_ns=offer, post_return_ns=now()))
                require(ready[route].wait(4), "expected write not observed: "+route)
        finally:
            box.close()
        report = consumer.result(timeout=5)
    for timer in timers:
        timer.join(1)
        require(not timer.is_alive(), "unsettled timer")
    if written:
        status = app.confirmation_status()
        require(status["pending"] == status["failed"] == 0 and status["confirmed"] == len(writes),
                "unconfirmed writes")

    require(sync.result == "active" and sync.revision == 1, "task not admitted")
    require(report["calls"] == 0 and report["received"] == 2 and report["alerts"] == 1
            and report["answers"] == 1 and report["visible"] == len(writes), "delivery count")
    require(box.status()["complete"] and not box.status()["rejected"], "incomplete ingress")
    # The SDK records the local receiver return, never the external confirmation.
    # snapshot checks playback. The external clock is recorded by this host.
    events, evidence = replay.snapshot(app)
    for entry, event in zip(inputs, events, strict=True):
        entry["admitted_ms"] = event.at
        entry["source"] = event.source
        require(entry["offer_ns"]//1_000_000 <= event.at <= entry["post_return_ns"]//1_000_000,
                "admission clock")
        require((event.source == "inbox") == (entry["route"] == "urgent"), "source order")
    for w, logged in zip(writes, evidence["terminal"], strict=True):
        require((w["kind"],w["text"],w["admitted"]) == (logged["kind"],logged["text"],logged["admitted"]),
                "receipt mismatch")
        w["sdk_local_ns"] = logged["printed_ns"]
        require(w["write_ns"] <= w["return_ready_ns"] <= w["sdk_local_ns"], "ack clock")
    actions = [w for w in writes if w["route"]]
    require([w["route"] for w in actions] == order, "missing or repeated action")
    a, b = actions
    offered, accepted = inputs[1]["offer_ns"], inputs[1]["post_return_ns"]
    require(a["write_ns"] < offered <= accepted and offered <= b["write_ns"], "second input timing")
    require(a["confirmation_ns"]-a["write_ns"] >= delay_ms*1_000_000, "short hold")
    def ms(delta):
        return round(delta/1_000_000, 3)
    return dict(first=first, second=order[1], slots=slots, mode="written" if written else "sync", requested_hold_ms=delay_ms,
                inputs=inputs, terminal=writes, report=report, ingress=box.status(),
                first_write_to_ack_ms=ms(a["confirmation_ns"]-a["write_ns"]),
                first_write_to_second_offer_ms=ms(offered-a["write_ns"]),
                second_post_ms=ms(accepted-offered),
                second_post_return_before_first_true=accepted < a["confirmation_ns"],
                second_write_before_first_true=b["write_ns"] < a["confirmation_ns"],
                second_write_minus_first_ack_ms=ms(b["write_ns"]-a["confirmation_ns"]),
                second_offer_to_write_ms=ms(b["write_ns"]-offered),
                second_post_return_to_write_ms=ms(b["write_ns"]-accepted),
                second_offer_to_ack_ms=ms(b["confirmation_ns"]-offered),
                second_write_within_1s=b["write_ns"]-offered <= 1_000_000_000)


def main():
    require(len(sys.argv) == 2 and sys.flags.isolated and sys.dont_write_bytecode,
            "python -I -B -X utf8 probe.py <release directory>")
    version, wheel = check_release(Path(sys.argv[1]).resolve())
    modes = (False, True) if version in ("0.4.0.dev49","0.4.0.dev51") else (False,)
    rows = [trial(first, delay, written=mode, slots=slots)
            for slots in (1, 2) for first in ("urgent", "query")
            for delay in (0, DELAY_MS) for mode in modes]
    return dict(version=version, wheel_sha256=wheel, scope="synthetic-local-memory",
                query="/查", urgent=dict(text=TEXT, assigned=True, read=True, push=True, urgent=True),
                gap_ms=GAP_MS, runs=rows)


if __name__ == "__main__":
    try:
        result = main()
    except (Exception, SystemExit) as error:
        print(json.dumps(dict(error=type(error).__name__, detail=str(error)), ensure_ascii=False))
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
