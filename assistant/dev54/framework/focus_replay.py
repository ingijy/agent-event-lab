"""One fresh synthetic session per plan. No policy, scoring or inference here."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import sys
from threading import Condition
from time import monotonic

from eventlab.hub import EventHub, Feed
from eventlab.replay import VERSION
from eventlab.topics import FocusOwner, FocusSession


class _ObservedHub(EventHub):
    """Observe only the existing consumer's quiescent pause, never simulate a receipt."""
    def __init__(self, *args):
        super().__init__(*args)
        self.signal = Condition()
        self.idle_through = -1

    def pause(self, active, deadline):
        # dispatch() calls pause only after catch_up(), reads and jobs. There
        # is one producer. A previous pause cannot cover a later admission.
        if not active and deadline is None and self.deadline() is None:
            status = self.status()
            if status["consumed"] == status["accepted"]:
                with self.signal:
                    self.idle_through = status["consumed"]
                    self.signal.notify_all()
        return super().pause(active, deadline)

    def stopped(self, future):
        with self.signal:
            self.signal.notify_all()

    def settle(self, future, end):
        target = self.status()["accepted"]
        with self.signal:
            self.signal.wait_for(lambda: self.idle_through >= target or future.done(),
                                 max(0, end - monotonic()))
            return self.idle_through >= target and not future.done() and monotonic() <= end


def _feed(person, table):
    def get(key):
        return table.get(key, (None,))[0]

    def permit(who, key, rev, purpose):
        current = table.get(key)
        return (who == person and current is not None and current[0]["version"] == rev
                and purpose in current[1] and purpose in {"read", "push", "invalidate"})
    return Feed(get, permit, columns={"version": "version", "text": "text"})


def _send(step, row, box, owner, seq, tables, route):
    op = step["op"]
    if op in ("put", "permit", "poll"):
        source, key = step["source"], step["key"]
        table = tables[source]
        if op != "poll":
            snapshot = dict(step["row"]) if op == "put" else table[key][0]
            table[key] = snapshot, frozenset(step["allow"])
        port = box.port(source)
        row["api"] = "port." + route
        if route == "notify":
            port.notify(key)
        else:
            port.refresh([key])
        return
    if op == "literal":
        row.update(api="owner.work", command=step["text"])
        owner.work(seq, row["command"])
    elif op == "read":
        row.update(api="owner.post_once", command="只查一次来信 " + step["topic"])
        owner.post_once(seq, row["command"])
    elif op == "watch":
        row.update(api="owner.follow", source=step["source"], topic=step["topic"])
        owner.follow(seq, step["source"], step["topic"])
    elif op in ("clear", "status"):
        call = owner.clear if op == "clear" else owner.settings
        row["api"] = "owner." + call.__name__
        call(seq)
    else:
        raise ValueError("unsupported operation")


def collect(plan):
    """Replay a trusted synthetic schedule, one completed operation at a time."""
    result = {"id": plan["id"], "version": VERSION, "steps": [], "tail": []}
    for step in plan["steps"]:
        result["steps"].append(dict(op=step["op"], submitted=False, settled=False, notes=[]))
    sink = result["tail"]

    def receive(note):
        entry = dict(kind=note.kind, text=note.text, reference=getattr(note, "reference", None))
        if hasattr(note, "label"):
            entry["label"] = note.label
        sink.append(entry)
        return True

    def diagnostic(exc):
        return f"{type(exc).__name__}: {exc}"

    try:
        person, route = plan["person"], plan["route"]
        labels = {s["id"]: s["label"] for s in plan["sources"]}
        if route not in ("notify", "refresh") or len(labels) != len(plan["sources"]):
            raise ValueError("invalid route or duplicate source")
        options = {"source_labels": labels}
        result.update(session=FocusSession.__name__, owner=FocusOwner.__name__, route=route)
        tables = {source: {} for source in labels}
        box = _ObservedHub(person, {s: _feed(person, t) for s, t in tables.items()})
        owner = FocusOwner(box)
        app = FocusSession(box, receiver=receive, work="local", allow_once=True, track_mail=True,
                            window=40, on_chat_limit="report", **options)
        seq = 0
        with ThreadPoolExecutor(1) as pool:
            worker = pool.submit(app.run, None, max_calls=0)
            worker.add_done_callback(box.stopped)
            try:
                for step, row in zip(plan["steps"], result["steps"]):
                    if worker.done():
                        break
                    sink = row["notes"]
                    if step["op"] not in ("put", "permit", "poll"):
                        seq += 1
                        row["seq"] = seq
                    end = monotonic() + 3
                    try:
                        _send(step, row, box, owner, seq, tables, route)
                        row["submitted"] = True
                    except Exception as exc:
                        row["error"] = diagnostic(exc)
                    if not box.settle(worker, end):
                        row.setdefault("error", "session stopped or idle not proven within 3 s")
                        break  # do not reattribute a delayed delivery to another input
                    row["settled"] = row["submitted"]
            finally:
                sink = result["tail"]
                box.close()
            worker.result()
    except Exception as exc:
        result["error"] = diagnostic(exc)
    if result["tail"] or "error" in result:
        for row in reversed(result["steps"]):
            if row["submitted"]:
                row["settled"] = False
                break
    return result

def read(path):
    if not path.is_file() or path.stat().st_size > 1_000_000:
        raise ValueError("请使用至多 1 MB 的合成回放")
    plan = json.loads(path.read_text("utf-8-sig"))
    if not 1 <= len(plan["steps"]) <= 500:
        raise ValueError("请使用 1 到 500 步的合成回放")
    return plan


if __name__ == "__main__":
    if VERSION != "0.4.0.dev54":
        raise RuntimeError("请使用随包安装的版本")
    plan = read(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("focus-plan.json"))
    result = collect(plan)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if "error" in result or result["tail"] or not all(r["settled"] for r in result["steps"]):
        raise SystemExit(1)
