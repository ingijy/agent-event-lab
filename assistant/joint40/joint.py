"""Public companion to the immutable dev40 trial. Stdlib only. Use synthetic data.
No inference service is started. A live provider must be supplied by the host.
"""
from pathlib import Path
from hashlib import sha256
import argparse
import json
import runpy
import sys

HERE = Path(__file__).resolve().parent
INDEX = "d24f6eb0730ecd319507d234e54723bbf8295094c69e8335651d227b78415037"
METHODS = ("direct", "batch", "simple", "focus", "selective")
BUNDLE = {"quiet": ("low.json", "low.target.json"),
          "sound": ("D/first/scene.json", "D/first/target.json"),
          "new": ("C/scene.json", "C/truth.json")}


def check(value, msg):
    if not value:
        raise ValueError(msg)


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def portable():
    """A new module is loaded per arm, in the venv of the verified package."""
    root = Path(sys.prefix).resolve().parent
    index = root / "SHA256.json"
    check(digest(index) == INDEX, "install directly inside an extracted dev40 package")
    manifest = json.loads(index.read_bytes())
    bundle = root / "measurements/portable"
    for name in ("run.py", "stream.py", "scoped.py", "policies.py", "score.py"):
        p = bundle / name
        check(p.resolve() == p and digest(p) == manifest[p.relative_to(root).as_posix()], str(name))
    run = runpy.run_path(str(bundle / "run.py"))
    return run, run["installed"](), runpy.run_path(str(bundle / "score.py"))


def selective(base):
    """Experimental decision policy, only for data explicitly cleared for model use.
    The model has no authority to read or set anything. No turns are rewritten.
    """
    from eventlab.focus import intent

    class Policy(base):
        def _collect(self, event, row):
            kind, i = row["kind"], row["i"]
            if kind in ("owner", "once"):
                return super()._collect(event, row)
            data = row["facts"]
            local = False
            if kind == "mail":
                last = self.state.latest.get((event.source, event.key))
                shown = event.key in self.state.changes.shown
                if not self.state.mail_allowed:
                    reason = "no_push_scope"
                elif last and event.seq <= last.seq:
                    # An old retransmission is not a fresh instruction. A conflicting
                    # payload for the current key may invalidate an earlier push.
                    local = shown and event.seq == last.seq and not last.same_payload(event)
                    reason = "duplicate_or_conflict"
                elif not data["direct"]:
                    local = shown
                    reason = "recipient"
                elif shown:
                    local = True
                    reason = "followup"
                elif intent(data["value"]) not in ("cc", "done"):
                    return super()._collect(event, row)
                else:
                    reason = "explicitly_informational"
            elif kind == "process":
                local = data["exit"] != 0 or event.key in self.state.changes.shown
                reason = "exit"
            elif kind == "sample":
                local = data["value"] <= data["low"]
                reason = "limit"
            else:
                reason = "connection"
            self.prepared.append((event, i, local, event.at, reason))
    return Policy


def run_one(scene, method, slots, provider=None, *, trace=False):
    check(method in METHODS and type(slots) is int and slots in (1, 2), "arm")
    run, stream, _ = portable()
    stream.validate(scene)
    if method == "selective":
        # This optional sibling arm alone uses a substitute policy in a fresh module.
        # The installed wheel and on-disk comparison code stay unchanged.
        stream.VotedSession = selective(stream.VotedSession)
        stream.BUILDS += (method,)
    if provider is None:
        provider = stream.Controlled(hold_ms=260)
    check(type(provider.real) is bool, "provider.real")
    if trace:
        # Attach a read-only observer to actual loopback chunks. No body is recorded
        # here. The base toolkit already preserves the complete synthetic reply.
        from threading import local
        per_thread = local()
        original = stream.Meter

        class TimedMeter(original):
            def __call__(self, job):
                per_thread.points = []
                try:
                    return super().__call__(job)
                finally:
                    del per_thread.points

            def __init__(self, box, inner):
                def call(job):
                    def observe(chunk):
                        if chunk.strip():
                            per_thread.points.append(box.us())
                    try:
                        return inner.observe(job, observe)
                    finally:
                        with self.lock:
                            for item in reversed(self.rows):
                                if item.get("chunks_us") is not None or item["kind"] != job.kind:
                                    continue
                                if job.kind == "chat":
                                    if item["owner"] != job.events[0].seq:
                                        continue
                                elif item["rows"] != [r["i"] for r in job.history]:
                                    continue
                                item["chunks_us"] = list(per_thread.points)
                                break
                super().__init__(box, call)
        stream.Meter = TimedMeter
    return stream.trial(scene, method, slots, provider)


def grade(d, scene, target, grader, audit):
    """Call only after real receipts and requests are saved. Never pass targets to run_one."""
    result = audit(d, scene)
    if "failure" in d:
        return dict(audit=result, failure=d["failure"])
    if d["method"] != "selective":
        grader["identity"](d, scene, None)
    else:
        check(d["input"] == grader["tag"](scene) and d["scene"] == scene["id"]
              and d["wheel"] == grader["WHEEL"], "selective binding")
        for i, (entry, row) in enumerate(zip(d["ledger"], scene["steps"], strict=True), 1):
            e, kind = entry["event"], row[1]
            if kind in ("mail", "process"):
                check(e["seq"] == row[3] and e["value"] == row[5] and
                      entry["facts"]["key"] == row[2] and
                      entry["facts"]["direct"] == (row[4] if kind == "mail" else row[4] != 0) and
                      (kind == "mail" or entry["facts"]["exit"] == row[4]), "source")
            elif kind == "sample":
                check([e[k] for k in ("generation", "seq", "sample_ms", "value")] == row[2:], "sample")
            elif kind in ("open", "close"):
                check(e["operation"] == kind, "device")
            else:
                check(entry["facts"]["value"] == row[-1], "owner")
    check(target["id"] == scene["id"] and target.get("input", d["input"]) == d["input"], "target")
    for r in d["requests"]:
        chunks = r.get("chunks_us", [])
        check(chunks == sorted(chunks) and all(r["start_us"] <= t <= r["end_us"] for t in chunks),
              "chunk timing")
    g = grader["score"](d, scene, target)
    check(result["usage"]["total"] == g["metrics"]["total"] or not result["ok"], "total")
    return dict(audit=result, **g)


def example(which, method, slots):
    run, stream, grader = portable()
    path, criteria = BUNDLE[which]
    scene = run["read"](HERE/path)
    target = run["read"](HERE/criteria)
    run["bind"](scene, target, stream.tag(scene))
    d = run_one(scene, method, slots)
    g = grade(d, scene, target, grader, runpy.run_path(str(HERE/"B/audit.py"))["audit"])
    return {"run": d, "score": g}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Offline wall-clock test. No live provider or measured token counts.")
    ap.add_argument("case", choices=BUNDLE)
    ap.add_argument("method", choices=METHODS)
    ap.add_argument("slots", type=int, choices=(1, 2))
    args = ap.parse_args()
    result = example(args.case, args.method, args.slots)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    raise SystemExit(0 if result["score"]["audit"]["ok"] and result["score"].get("metrics", {}).get("ok") else 1)
