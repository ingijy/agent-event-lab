"""Bounded 25 Hz multi-source sessions. No labels, files from users or network providers."""
import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import time

from eventlab.cli import fingerprint
from eventlab.ingress import LiveInbox
from eventlab.live import send_lane
from eventlab.model import LocalModel
from .guard import ORDER, Guard, plan, planned
from .host import current_model, session
from .record import Meter, write_line
from .run_joint import outputs
from .run_live import Trace
from .run_roles import sample, warm

MAX_CALLS = 60


def unpack(packets, stamps):
    if (any(type(index) is not int or type(t) is not int for index, t in stamps)
            or sorted(i for i, _ in stamps) != list(range(len(packets)))):
        raise ValueError("unbalanced input")
    received = [replace(packets[i], at=t) for i, t in stamps]
    if any(a.at > b.at for a, b in zip(received, received[1:])):
        raise ValueError("non-monotone input")
    return received


def pack(packets, events):
    index = {e.identity: i for i, e in enumerate(packets)}
    stamps = [[index[e.identity], e.at] for e in events]
    if unpack(packets, stamps) != events:
        raise ValueError("changed input")
    return stamps


def pump(lane, channel, stop):
    # Identical sending contract to the demo with interruptible waits between events.
    for e in lane:
        if stop.is_set():
            return
        while (remaining := e.at - channel.clock()) > 0:
            if stop.wait(remaining / 1000):
                return
        send_lane(channel, (e,))


def block(index, model, sample_point, *, lanes=None, interval=10):
    import threading

    arm = ORDER[index]
    trace = Trace(Guard(arm))
    if lanes is None:
        _, lanes = plan(index >= 3)
    packets = planned(lanes)
    info = dict(kind="trial", index=index, arm=arm, planned_sha256=fingerprint(packets))
    done = threading.Event()
    channel, meter = LiveInbox(), Meter(model)
    try:
        with ThreadPoolExecutor(len(lanes) + 1) as pool:
            worker = pool.submit(channel.run, meter, trace, max_calls=MAX_CALLS)
            sources = {pool.submit(pump, lane, channel, done) for lane in lanes.values()}
            deadline = time.monotonic() + interval
            try:
                while sources:
                    completed, sources = wait(sources, timeout=max(0, deadline - time.monotonic()),
                                              return_when=FIRST_COMPLETED)
                    for producer in completed:
                        producer.result()
                    if worker.done():
                        worker.result()
                        raise RuntimeError("consumer ended early")
                    if time.monotonic() >= deadline:
                        sample_point(index, channel)
                        deadline += interval
            finally:
                done.set()
                channel.close()
            worker.result()
        info.update(stamps=pack(packets, trace.arrivals), stream_sha256=fingerprint(trace.arrivals), error=None)
    except Exception as exc:
        info.update(error=type(exc).__name__, processed=len(trace.arrivals))
    info.update(run=outputs(trace), timeline=trace.timeline, ingress=channel.status(), **meter.evidence())
    return info


def point(port, host, proc, warnings):
    import psutil

    client = psutil.Process()
    cpu = client.cpu_times()
    stats = sample(proc, "cuda")
    battery = psutil.sensors_battery()
    stats.update(client_rss_mib=round(client.memory_info().rss / 2**20, 2),
                 client_cpu_s=round(cpu.user + cpu.system, 3), cpu_total_pct=psutil.cpu_percent(),
                 on_battery=bool(battery and not battery.power_plugged))
    resident = current_model(port, host["sha256"])
    valid = (not warnings and not stats["on_battery"] and stats["available_mib"] >= 1500
             and stats["temp_c"] < 83 and stats["free_mib"] >= 2500
             and resident["size"] == resident["size_vram"] and host["runner_parallel"] == [host["slots"]])
    return dict(sample=stats, resident=resident, runner_parallel=host["runner_parallel"], valid=valid)


def run(path):
    import psutil

    if path.exists():
        raise FileExistsError(path)
    name = "llama3.1:8b"
    with session(name) as (port, host, proc, warnings):
        provider = LocalModel(name, port, timeout=45, structured=True)
        with path.open("x", encoding="utf-8", newline="\n") as f:
            origin = time.perf_counter()
            write_line(f, kind="host", host=host, started=datetime.now(timezone.utc).isoformat(),
                       temperature=0, schema=True, max_tokens=256, order=ORDER, interval=10)
            def checkpoint(index, channel=None):
                entry = point(port, host, proc, warnings)
                progress = {} if channel is None else dict(ingress=channel.status(), local_ms=channel.clock())
                write_line(f, kind="sample", index=index, wall_s=round(time.perf_counter()-origin, 3),
                           **entry, **progress)
                if not entry["valid"]:
                    raise RuntimeError("stopping on resource limit, residency or truncation")

            try:
                psutil.cpu_percent()
                warm(provider, f, "index")
                calls = 1
                checkpoint(-1)
                for i, arm in enumerate(ORDER):
                    record = block(i, provider, checkpoint)
                    write_line(f, **record)
                    calls += len(record["attempts"])
                    if (record["error"] or record["run"]["invalid"] or not record["ingress"]["complete"]
                            or warnings or any(not a.get("usage") or a["finish_reason"] != "stop"
                                               or a["usage"][0] >= host["context"] for a in record["attempts"])):
                        raise RuntimeError("incomplete experiment")
                    print("block", i, arm, "attempts", calls, "elapsed", round(time.perf_counter()-origin), flush=True)
                    del record
                    checkpoint(i)
                write_line(f, kind="complete", calls=calls, warnings=warnings,
                           elapsed=round(time.perf_counter() - origin, 3), runner_parallel=host["runner_parallel"])
            except Exception as exc:
                write_line(f, kind="abort", error=type(exc).__name__, warnings=warnings)
                raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    run(parser.parse_args().out)
