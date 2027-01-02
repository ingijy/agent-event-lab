"""Compare sync, Written and after_write on the same local in-memory terminal.

As in dev51, input 2 is offered 100 ms after write 1. Only action 1 has an
outer confirmation (0 or 1200 ms). The unchanged sync path blocks its owner.
Written uses one timer. after_write uses one dedicated acknowledgement worker
and one permit, independent of model slots. No retry or best-of selection.
"""
from concurrent.futures import ThreadPoolExecutor, Future
from threading import Event, Timer, get_ident
from contextlib import ExitStack, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import runpy
import sys
from time import perf_counter_ns, sleep

INSTALL_CHECK = 'bf392abf8912e42b5c8bc7fd7388154bf1b8a8ff0a56ba8c5d5fb247a4f4e01f'
WHEEL = '9f881811459fbc813ec2a7527e35fd69fd5c8ddec45d0582dc61d999e771efb3'
TEXT = "加急，请立刻去西门接应送展车辆。"
GAP_MS = 100
DELAY_MS = 1200


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def check_release(folder):
    path = folder / "验安装.py"
    pin = sha256(path.read_bytes()).hexdigest()
    require(pin == INSTALL_CHECK, "install checker mismatch")
    checker = runpy.run_path(str(path))
    require(checker["VERSION"] == "0.4.0.dev54" and checker["WHEEL_SHA"] == WHEEL,
            "dev54 wheel binding")
    with redirect_stdout(StringIO()):
        checker["verify_install"]()
    return checker["VERSION"], WHEEL


def trial(first, delay_ms, *, written=False, slots=1, after=False, trace=None):
    from eventlab import replay
    from eventlab.assignments import Assignment, AssignmentInbox
    from eventlab.session import OwnerInput, Session

    require(not (written and after), "one confirmation method per trial")
    mode = "after_write" if after else "written" if written else "sync"
    task = Assignment(1, "owner", "active", TEXT, read=True, push=True, urgent=True)
    box = AssignmentInbox("owner", {"dispatch": {"west":task}.__getitem__})
    owner, urgent = OwnerInput(box), box.tasks("dispatch")
    order = [first, "query" if first == "urgent" else "urgent"]
    ready = {k:Event() for k in order}
    inputs, writes, timers = [], [], []
    if trace is not None:
        trace.update(first=first, second=order[1], slots=slots, mode=mode,
                     requested_hold_ms=delay_ms, inputs=inputs, terminal=writes)
    receipt = {}

    def now():
        return perf_counter_ns()-box.origin

    def display(note, route):
        # The same local append precedes every signal, sleep and hand-off.
        record = dict(route=route, kind=note.kind, text=note.text, admitted=note.admitted,
                      origin=note.origin, reference=getattr(note,"reference",None))
        writes.append(record)
        record["write_ns"] = now()
        if route:
            ready[route].set()
        return record

    def write_visible(note, number):
        require(not receipt, "unexpected second delayed write")
        record = display(note, first)
        receipt.update(number=number, owner=get_ident(), write_ns=record["write_ns"],
                       origin=box.origin)
        return True

    def wait_ack(number, seconds):
        # Only a receipt number crosses to this worker. The same blocking
        # delay as sync starts after display, never during ingress.
        if number != receipt["number"] or get_ident() == receipt["owner"]:
            return False
        if delay_ms / 1000 > seconds:
            return False
        if delay_ms:
            sleep(delay_ms / 1000)
        receipt["confirmation_ns"] = perf_counter_ns()-receipt["origin"]
        return True

    def receive(note):
        route = None
        if note.kind == "answer" and note.origin == ("manual",1) and "所有提醒类别已开启" in note.text:
            route = "query"
        elif (note.kind == "push" and TEXT in note.text and getattr(note,"reference",None)
              and getattr(note,"mail_status",None) == "current"):
            route = "urgent"
        delayed = route == first and not ready[first].is_set()
        if delayed and after:
            signal = deferred(note)
            writes[-1]["return_ready_ns"] = now()
            return signal
        record = display(note, route)
        if delayed:
            if written:
                from eventlab.session import Written
                confirmation = Future()

                def release():
                    remaining = (record["write_ns"] + delay_ms*1_000_000 - now())/1e9
                    if remaining > 0:
                        sleep(remaining)
                    record["confirmation_ns"] = now()
                    confirmation.set_result(True)

                timer = Timer(delay_ms/1000, release)
                timer.start()
                timers.append(timer)
                signal = Written(confirmation)
                record["return_ready_ns"] = now()
                return signal
            if delay_ms:
                sleep(delay_ms/1000)
        record["confirmation_ns"] = record["return_ready_ns"] = now()
        return True

    def settle():
        # The pools have already joined, including on an aborted trial. Save
        # the worker's scalar clock in the host trace, without passing it text.
        for timer in timers:
            timer.join(2)
        if "confirmation_ns" in receipt:
            for record in writes:
                if record["route"] == first and record["write_ns"] == receipt["write_ns"]:
                    record["confirmation_ns"] = receipt["confirmation_ns"]
                    break

    # The producer never calls the receiver. It submits the second input without
    # waiting for acknowledgement or the SDK's next opportunity to poll the queue.
    with ExitStack() as resources:
        resources.callback(settle)
        if after:
            from eventlab.receivers import after_write
            # Join the dispatch owner first, then close and join its receipt pool.
            receipts = resources.enter_context(ThreadPoolExecutor(max_workers=1))
            deferred = after_write(receipts, write_visible, wait_ack,
                                   capacity=1, io_timeout_ms=4000)
        app = Session(box, slots=slots, receiver=receive, capture=True, track_mail=True, urgent_on_ready=True)
        pool = resources.enter_context(ThreadPoolExecutor(max_workers=1))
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
                if not ready[route].wait(4):
                    if consumer.done():
                        consumer.result()
                    raise ValueError("expected write not observed: "+route)
        finally:
            box.close()
        report = consumer.result(timeout=5)
    for timer in timers:
        require(not timer.is_alive(), "unsettled timer")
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
    if after:
        require(receipt["write_ns"] == a["write_ns"] and "confirmation_ns" in a,
                "unmatched first confirmation")
    offered, accepted = inputs[1]["offer_ns"], inputs[1]["post_return_ns"]
    require(a["write_ns"] < offered <= accepted and offered <= b["write_ns"], "second input timing")
    require(a["confirmation_ns"]-a["write_ns"] >= delay_ms*1_000_000, "short hold")
    def ms(delta):
        return round(delta/1_000_000, 3)
    return dict(first=first, second=order[1], slots=slots, mode=mode, requested_hold_ms=delay_ms,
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


def main(result=None):
    require(len(sys.argv) == 2 and sys.flags.isolated and sys.dont_write_bytecode,
            "python -I -B -X utf8 pressure/confirmation.py <release directory>")
    version, wheel = check_release(Path(sys.argv[1]).resolve())
    if result is None:
        result = {}
    result.update(version=version, wheel_sha256=wheel, scope="synthetic-local-memory",
                  query="/查", urgent=dict(text=TEXT, assigned=True, read=True, push=True, urgent=True),
                  gap_ms=GAP_MS, runs=[])
    for slots in (1, 2):
        for first in ("urgent", "query"):
            for delay in (0, DELAY_MS):
                for mode in ("sync", "written", "after_write"):
                    result["failed_run"] = {}
                    row = trial(first, delay, written=mode == "written", slots=slots,
                                after=mode == "after_write", trace=result["failed_run"])
                    result["runs"].append(row)
                    del result["failed_run"]
    return result


if __name__ == "__main__":
    result = {}
    try:
        main(result)
    except (Exception, SystemExit) as error:
        result.update(error=type(error).__name__, detail=str(error))
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
