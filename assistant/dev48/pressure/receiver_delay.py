"""Two successful writes per trial. Only the first receiver return is delayed."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import runpy
import sys
from threading import Event
from time import perf_counter_ns, sleep

INSTALL_CHECK = "836aef50b93fe6f7d082b777e4bb53ba53fdffb324291e5907d8718afe7ad86d"
WHEEL = "3b331ffe1491d080e7f35066c882d4642d3d65490077f54ac3d8607b77e3f1d9"
TEXT = "加急，请立刻去西门接应送展车辆。"
GAP_MS = 100
DELAY_MS = 1200


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def check_release(folder):
    path = folder / "验安装.py"
    require(sha256(path.read_bytes()).hexdigest() == INSTALL_CHECK, "install checker mismatch")
    checker = runpy.run_path(str(path))
    require(checker["WHEEL_SHA"] == WHEEL, "wheel binding")
    with redirect_stdout(StringIO()):
        checker["verify_install"]()
    return checker["VERSION"]


def trial(first, delay_ms):
    from eventlab import replay
    from eventlab.assignments import Assignment, AssignmentInbox
    from eventlab.session import OwnerInput, Session

    task = Assignment(1, "owner", "active", TEXT, read=True, push=True, urgent=True)
    box = AssignmentInbox("owner", {"dispatch": {"west":task}.__getitem__})
    owner, urgent = OwnerInput(box), box.tasks("dispatch")
    order = [first, "query" if first == "urgent" else "urgent"]
    ready = {k:Event() for k in order}
    inputs, writes = [], []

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
            if route == first and delay_ms:
                sleep(delay_ms/1000)
        record["return_ready_ns"] = now()
        return True

    app = Session(box, receiver=receive, capture=True, track_mail=True, urgent_on_ready=True)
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
        report = consumer.result(timeout=4)

    require(sync.result == "active" and sync.revision == 1, "task not admitted")
    require(report["calls"] == 0 and report["received"] == 2 and report["alerts"] == 1
            and report["answers"] == 1 and report["visible"] == len(writes), "delivery count")
    require(box.status()["complete"] and not box.status()["rejected"], "incomplete ingress")
    # snapshot also verifies playback. printed_ns is measured after receiver True,
    # on the same clock as the producer and in-memory terminal above.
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
        w["sdk_ack_ns"] = logged["printed_ns"]
        require(w["write_ns"] <= w["return_ready_ns"] <= w["sdk_ack_ns"], "ack clock")
    actions = [w for w in writes if w["route"]]
    require([w["route"] for w in actions] == order, "missing or repeated action")
    a, b = actions
    offered, accepted = inputs[1]["offer_ns"], inputs[1]["post_return_ns"]
    require(a["write_ns"] < offered <= accepted and offered <= b["write_ns"], "second input timing")
    require(a["return_ready_ns"]-a["write_ns"] >= delay_ms*1_000_000, "short hold")
    def ms(delta):
        return round(delta/1_000_000, 3)
    return dict(first=first, second=order[1], requested_hold_ms=delay_ms,
                inputs=inputs, terminal=writes, report=report, ingress=box.status(),
                first_write_to_ack_ms=ms(a["sdk_ack_ns"]-a["write_ns"]),
                first_write_to_second_offer_ms=ms(offered-a["write_ns"]),
                second_post_ms=ms(accepted-offered),
                second_post_return_before_first_true=accepted < a["return_ready_ns"],
                second_write_before_first_true=b["write_ns"] < a["return_ready_ns"],
                second_write_minus_first_ack_ms=ms(b["write_ns"]-a["sdk_ack_ns"]),
                second_offer_to_write_ms=ms(b["write_ns"]-offered),
                second_post_return_to_write_ms=ms(b["write_ns"]-accepted),
                second_offer_to_ack_ms=ms(b["sdk_ack_ns"]-offered),
                second_write_within_1s=b["write_ns"]-offered <= 1_000_000_000)


def main():
    require(len(sys.argv) == 2 and sys.flags.isolated and sys.dont_write_bytecode,
            "python -I -B -X utf8 probe.py <release directory>")
    version = check_release(Path(sys.argv[1]).resolve())
    rows = [trial(first,delay) for first in ("urgent","query") for delay in (0, DELAY_MS)]
    return dict(version=version, wheel_sha256=WHEEL, scope="synthetic-local-memory",
                query="/查", urgent=dict(text=TEXT, assigned=True, read=True, push=True, urgent=True),
                gap_ms=GAP_MS, runs=rows)


if __name__ == "__main__":
    try:
        result = main()
    except (Exception, SystemExit) as error:
        print(json.dumps(dict(error=type(error).__name__, detail=str(error)), ensure_ascii=False))
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
