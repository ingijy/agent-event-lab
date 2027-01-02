"""Synthetic film archive shift. Run with Python 3.10+ and an eventlab installation.

Two real threads, one receiver. A manager returns the middle job while the
screen is getting ready. Its notification lags behind the urgent new job.
The receiver makes no decisions about what is safe to print.

The first column is the SDK's timestamp. written_ns records each completed
terminal flush from this run's own monotonic origin. Compare order, not speed.
Installed SDK: python -I -B -X utf8 desk.py
"""
from contextlib import contextmanager
from dataclasses import replace
from itertools import zip_longest
import json
import re
from threading import Event, Lock, Thread
from time import perf_counter_ns

from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.owner import OwnerInput
from eventlab.session import Session, terminal


FIRST = {
    "label": "替甲库的拷贝盒换上蓝签。",
    "reel": "把丙架的第七卷送进放映室。",
    "cart": "将修复车交给东侧装卸台。",
}
URGENT = "放映员临时换厅，请把备份声轨送到二厅。"
WAIT = 4.0


def require(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def run(guarded):
    mode = "mail_commit" if guarded else "receiver"
    print("\n==", mode, "==", flush=True)
    start = perf_counter_ns()
    times, writes, errors, stats = {}, [], [], {}
    gates = {name: Event() for name in (*FIRST, "paused", "prepare", "ready", "corrected", "urgent")}
    fence = Lock()
    records = {}
    # A single local publisher swaps immutable snapshots. Reads never wait on
    # the commit lock, including when the SDK consults them inside that lock.
    box = AssignmentInbox("me", {"desk": lambda key: records[key]})
    source, owner = box.tasks("desk"), OwnerInput(box)
    armed = False

    def mark(name):
        times[name] = perf_counter_ns() - start

    def wait(name):
        require(gates[name].wait(WAIT), "timeout at " + name)

    @contextmanager
    def locked():
        require(fence.acquire(timeout=WAIT), "commit lock timeout")
        try:
            yield
        finally:
            fence.release()

    def publish(name, updates):
        nonlocal records
        with locked():
            records = records | updates
            mark(name)

    def produce():
        for key, text in FIRST.items():
            publish(key, {key: Assignment(1, "me", "active", text, read=True,
                                           push=True, invalidate=True)})
            source.notify(key)
            wait(key)  # An actual write, never queue admission.
        owner.work(1, "暂停事项提醒")
        wait("paused")
        publish("away", {k: replace(row, revision=2, assignee="late_shift")
                         for k, row in records.items()})
        source.refresh(tuple(FIRST))
        owner.work(2, "恢复全部事项提醒")
        wait("prepare")
        # Only the assignee and revision change for the middle job. Both
        # neighbours remain withdrawn. The urgency comes from another key.
        publish("back", {"reel": replace(records["reel"], revision=3, assignee="me"),
                         "audio": Assignment(1, "me", "active", URGENT,
                                             read=True, push=True, urgent=True)})
        source.notify("audio")
        mark("urgent_queued")
        gates["ready"].set()
        # No queue notification about the changed owner can help until
        # the screen has actually printed a correction.
        wait("corrected")
        wait("urgent")
        mark("return_notify_start")
        source.notify("reel")
        owner.work(3, "查看待办")

    @contextmanager
    def commit():
        nonlocal armed
        if armed:
            armed = False
            mark("prepare")
            gates["prepare"].set()
            wait("ready")  # Simulated screen preparation, outside fence.
            mark("ready")
        with locked():
            yield

    def show(note):
        nonlocal armed
        ok = terminal(note)
        written = perf_counter_ns() - start
        refs = getattr(note, "references", ()) or (
            (note.reference,) if hasattr(note, "reference") else ())
        status = getattr(note, "mail_status", "")
        writes.append(dict(ns=written, kind=note.kind, label=note.label,
                           text=note.text, refs=refs, status=status, origin=note.origin))
        if note.kind == "push" and status == "current":
            if URGENT in note.text:
                gates["urgent"].set()
            for key, body in FIRST.items():
                if body in note.text:
                    gates[key].set()
        if note.kind == "notice" and note.label == "事项设置":
            if note.origin == ("manual", 1) and "事项提醒已暂停" in note.text:
                times["paused"] = written
                gates["paused"].set()
            if note.origin == ("manual", 2) and "全部事项提醒已开启" in note.text:
                times["resumed"] = written
                armed = True
        if note.kind == "push" and status == "unavailable":
            gates["corrected"].set()
        return ok

    def receive(note):
        if not guarded and note.kind == "push":
            with commit():
                return show(note)
        return show(note)

    def consume():
        session = Session(box, receiver=receive, track_mail=True, work="local",
                          window=5, group_resume=True, urgent_on_ready=True,
                          **({"mail_commit": commit} if guarded else {}))
        stats.update(session.run(None, max_calls=0))

    def worker(job):
        try:
            job()
        except Exception as exc:
            errors.append((job.__name__, repr(exc)))
        finally:
            box.close()

    threads = [Thread(target=worker, args=(fn,), daemon=True) for fn in (consume, produce)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(3 * WAIT)
        require(not t.is_alive(), "worker did not stop")
    print(json.dumps(dict(ns=times, written_ns=[w["ns"] for w in writes],
                          summary=stats, errors=errors), ensure_ascii=False))
    require(not errors, errors)
    require(box.status()["complete"] and stats["received"] == 11 and stats["calls"] == 0 and
            stats["visible"] == len(writes), "ingress or receipt mismatch")

    originals = [w for w in writes if w["kind"] == "push" and w["ns"] < times["paused"]]
    require(len(originals) == len(FIRST) and all(
        body in w["text"] and len(w["refs"]) == 1
        for body, w in zip(FIRST.values(), originals)), "unconfirmed originals")
    refs = {key: w["refs"][0] for key, w in zip(FIRST, originals)}
    require(len(set(refs.values())) == len(refs), "ambiguous receipt identity")
    corrections = [w for w in writes if w["kind"] == "push" and w["status"] == "unavailable"]
    order = [times[k] for k in ("paused", "away", "resumed", "prepare", "back",
                                "urgent_queued", "ready", "return_notify_start")]
    require(order == sorted(order) and times["ready"] <= corrections[0]["ns"]
            <= times["return_notify_start"], "wrong schedule")
    # Judge the printed words and numbers. A correct structured link alone
    # cannot compensate for misleading text on the actual display.
    require(all(re.findall(r"R[1-9][0-9]*", w["text"]) == list(w["refs"])
                for w in writes if w["refs"]), "printed references differ from metadata")
    retired = [ref for w in corrections for ref in re.findall(r"R[1-9][0-9]*", w["text"])]
    stable = [refs["label"], refs["cart"]]
    after = [w for w in writes if w["ns"] > times["resumed"]]
    pushes = [w for w in after if w["kind"] == "push" and w["status"] == "current"]
    answer = [w for w in after if w["origin"] == ("manual", 3) and w["kind"] == "answer"]
    urgent = [w for w in pushes if URGENT in w["text"] and "紧急" in w["text"]]
    require(len(urgent) == 1 and len(answer) == 2 and
            sum(URGENT in w["text"] and w["refs"] == urgent[0]["refs"] for w in answer) == 1 and
            sum(FIRST["reel"] in w["text"] for w in answer) == 1, "check both current tasks")
    returned = next(w["refs"][0] for w in answer if FIRST["reel"] in w["text"])
    verdict = dict(stable_missing=[r for r in stable if r not in retired],
                   wrong_stop=[r for r in retired if r not in stable],
                   repeated_stops=len(retired) - len(set(retired)),
                   urgent=len(urgent), original=refs["reel"], returned=returned,
                   other_pushes=[w["text"] for w in pushes if URGENT not in w["text"]],
                   paused_pushes=sum(w["kind"] == "push" and times["paused"] < w["ns"]
                                     < times["resumed"] for w in writes),
                   owner_answers=[w["text"] for w in answer])
    print(json.dumps(verdict, ensure_ascii=False))
    return [(w["kind"], w["label"], w["text"]) for w in writes], verdict, refs


if __name__ == "__main__":
    old, baseline, r = run(False)
    new, candidate, s = run(True)
    for i, (left, right) in enumerate(zip_longest(old, new), 1):
        if left != right:
            print("first_difference", i, left, right)
            break
    require(r == s and baseline["wrong_stop"] == [r["reel"]], "baseline did not reproduce")
    require(not candidate["wrong_stop"] and not candidate["other_pushes"] and
            candidate["returned"] == s["reel"], "stale, duplicate or renumbered")
    for result in (baseline, candidate):
        require(not result["stable_missing"] and not result["paused_pushes"] and
                not result["repeated_stops"] and result["urgent"] == 1, "missed or repeated delivery")
