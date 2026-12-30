"""One uninterrupted owner, no observation of the future and no personal inputs."""
import argparse
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime, timezone
from pathlib import Path
import threading
import time

from eventlab.attention import ALLOW, QUIET, AttentionEngine, MailInbox, MarkedMail
from eventlab.cli import fingerprint
from eventlab.domain import Event
from eventlab.model import LocalModel
from .endurance import CounterSink
from .host import session
from .record import Meter, write_line
from .run_guard import pack, point
from .run_joint import outputs
from .run_live import Trace
from .run_roles import warm

PERIOD = 20_000
INTERVAL = 15
LENGTHS = (2, 90)
NAME = "llama3.1:8b"


def plan(n):
    if n not in LENGTHS:
        raise ValueError("only the short exercise and a 30 minute session are defined")
    samples, mail, user = [], [], []
    for i in range(n):
        start = i * PERIOD
        for t in range(0, PERIOD, 40):
            value = "34" if 5000 <= t < 7000 else "25"
            samples.append(Event(start+t, "probe", "case", len(samples)+1, value))
        target = 0 if i % 4 < 2 else 6
        for j in range(8):
            if j == 7:
                cls, body = MarkedMail, "门卫请你接听值班电话。"
            else:
                cls = Event
                body = "请在五分钟内确认交接单。" if j == target else "已登记录入结果，无需操作。"
            source = "group" if j in (1, 3, 5) else "inbox"
            mail.append(cls(start+1200+j*10, source, f"m{i}-{j}", 1, "@我 " + body))
        mail.append(MarkedMail(start+16250, "inbox", f"m{i}-8", 1, "@我 设备已交接。"))
        for t, text in ((200, ALLOW if i % 2 == 0 else QUIET), (16000, "暂停所有提醒"), (16600, "恢复全部提醒")):
            user.append(Event(start+t, "control", "prefs", len(user)+1, text))
        for t, text in ((1180, f"请只输出算式 {37+i} + 16 的结果，不要单位。"),
                        (1300, "查看列表"), (1600, "查看列表 2"),
                        (5250, "当前探头温度是多少？"), (18000, "查看列表")):
            user.append(Event(start+t, "chat", "q", len(user)+1, text))
    return samples, mail, sorted(user, key=lambda e: e.at)


def ordered(lanes):
    return sorted((e for lane in lanes for e in lane), key=lambda e: e.at)


def counts(engine):
    return dict(current=len(engine.active), revisions=len(engine.by_ref), latest=len(engine.state.latest),
                cards=len(engine.state.cards), pushes=len(engine.out["notifications"]), logs=len(engine.out["log"]),
                pending=len(engine.pending), calls=len(engine.out["calls"]))


class Tracker(Trace):
    def __init__(self):
        super().__init__(AttentionEngine())
        self.out["log"] = CounterSink()
        self.snapshot = None

    def flush(self, at):
        super().flush(at)
        # Only the owner reads mutable state. A sample refers to a specific flush.
        self.snapshot = dict(at=at, index=len(self.timeline)-1, **counts(self.inner))


def feed(lane, channel, stop):
    for e in lane:
        while (remaining := e.at-channel.clock()) > 0:
            if stop.wait(remaining/1000):
                return
        if stop.is_set():
            return
        if isinstance(e, MarkedMail):
            channel.post_marked(e.key, e.seq, e.value, issued=e.issued)
        else:
            channel.post(e.source, e.key, e.seq, e.value, issued=e.issued)


def capture(lanes, provider, checkpoint, budget, interval=INTERVAL):
    planned = ordered(lanes)
    trace = Tracker()
    result = dict(kind="trial", planned_sha256=fingerprint(planned))
    stop = threading.Event()
    channel = MailInbox(max_events=len(planned))
    meter = Meter(provider)
    try:
        with ThreadPoolExecutor(1 + len(lanes)) as pool:
            consumer = pool.submit(channel.run, meter, trace, max_calls=budget)
            workers = {pool.submit(feed, lane, channel, stop) for lane in lanes}
            deadline = time.monotonic() + interval
            try:
                while workers:
                    done, _ = wait(workers | {consumer}, timeout=max(0, deadline-time.monotonic()),
                                   return_when=FIRST_COMPLETED)
                    for task in done:
                        task.result()
                    if consumer in done:
                        raise RuntimeError("early stop")
                    workers.difference_update(done)
                    if time.monotonic() >= deadline:
                        checkpoint(channel, trace)
                        deadline += interval
            finally:
                stop.set()
                channel.close()
            consumer.result()
        result.update(error=None, stamps=pack(planned, trace.arrivals), stream_sha256=fingerprint(trace.arrivals))
    except Exception as exc:
        result.update(error=type(exc).__name__, processed=len(trace.arrivals),
                      prefix=[[e.at, *e.identity] for e in trace.arrivals])
    result.update(timeline=trace.timeline, run=outputs(trace), final=counts(trace.inner),
                  ingress=channel.status(), **meter.evidence())
    return result


def run(path, n):
    import psutil

    if path.exists():
        raise FileExistsError(path)
    lanes = plan(n)
    with session(NAME) as (port, host, proc, warnings):
        provider = LocalModel(NAME, port, timeout=45, structured=True)
        with path.open("x", encoding="utf-8", newline="\n") as f:
            start = time.perf_counter()
            write_line(f, kind="host", host=host, started=datetime.now(timezone.utc).isoformat(), periods=n,
                       interval=INTERVAL, schema=True, max_tokens=256, temperature=0)

            def checkpoint(channel=None, trace=None):
                entry = point(port, host, proc, warnings)
                progress = {} if channel is None else dict(snapshot=trace.snapshot, ingress=channel.status(),
                                                             local_ms=channel.clock())
                write_line(f, kind="sample", wall_s=round(time.perf_counter()-start, 3), **progress, **entry)
                if not entry["valid"] or (trace and (trace.out["invalid"] or channel.status()["rejected"])):
                    raise RuntimeError("resource, request or admission failure")
                if trace:
                    print("session ms", progress["local_ms"], trace.snapshot, flush=True)

            try:
                psutil.cpu_percent()
                warm(provider, f, "index")
                checkpoint()
                result = capture(lanes, provider, checkpoint, n*3)
                write_line(f, **result)
                if (result["error"] or result["run"]["invalid"] or not result["ingress"]["complete"]
                        or warnings or any(not a.get("usage") or a["finish_reason"] != "stop"
                                           or a["usage"][0] >= host["context"] for a in result["attempts"])):
                    raise RuntimeError("incomplete continuous session")
                checkpoint()
                write_line(f, kind="complete", warnings=warnings, calls=1+len(result["attempts"]),
                           elapsed=round(time.perf_counter()-start, 3), runner_parallel=host["runner_parallel"])
            except Exception as exc:
                write_line(f, kind="abort", warnings=warnings, error=type(exc).__name__)
                raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--periods", choices=LENGTHS, type=int, default=2)
    args = parser.parse_args()
    run(args.out, args.periods)
