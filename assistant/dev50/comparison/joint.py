"""Public companion to the dev50 trial. Stdlib only. Use synthetic data.
No inference service is started. A live provider must be supplied by the host.
"""
from pathlib import Path
from hashlib import sha256
import argparse
import json
import runpy
import sys

HERE = Path(__file__).resolve().parent
FILES = {
    "stream.py": "3172de74866201ec8db5c34f57f9e730795e98da03769add201718614b9ea34e",
    "run.py": "64c7440674d3bda66bb05e771e3c1f0c2295dad574ced15dbc2f384d673d5e23",
    "policies.py": "2ac3f2c59d3603cd8ea5add74365c338ceb7e4502897e53ecdae8af6078ab4bd",
    "scoped.py": "1dddb4575f964daa1d7fc7e5f135006814b3a91c8730c785aeeea36aa729f005",
    "score.py": "82991a6cb604e5a6e0db6947d8f82fcf23ed721dd696c91cc86ce4b0419dc725"
}
METHODS = tuple(["focus","rule_first","simple","batch","linger","direct"])
BUNDLE = {
    "brief": [
        "portable/brief.json",
        "portable/brief.target.json"
    ],
    "quiet": [
        "low.json",
        "low.target.json"
    ],
    "sound": [
        "D/first/scene.json",
        "D/first/target.json"
    ],
    "shadow": [
        "C/scene.json",
        "C/truth.json"
    ],
    "new": [
        "unseen/scene.json",
        "unseen/truth.json"
    ],
    "fresh": [
        "fresh/scene.json",
        "fresh/truth.json"
    ],
    "radio": [
        "radio/scene.json",
        "radio/truth.json"
    ],
    "novel": ["novel/scene.json", "novel/truth.json"]
}


def check(value, msg):
    if not value:
        raise ValueError(msg)


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def portable():
    """A new module is loaded per arm, in the venv of the verified package."""
    bundle = HERE / "portable"
    for name, expected in FILES.items():
        p = bundle / name
        check(p.resolve() == p and digest(p)==expected, str(name))
    run = runpy.run_path(str(bundle / "run.py"))
    return run, run["installed"](), runpy.run_path(str(bundle / "score.py"))


def run_one(scene, method, slots, provider=None, *, trace=False):
    check(method in METHODS and type(slots) is int and slots in (1, 2), "arm")
    run, stream, _ = portable()
    stream.validate(scene)
    gate = stream.entrance(scene) if method == "linger" else None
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
    return stream.trial(scene, method, slots, provider, upstream=gate)


def grade(d, scene, target, grader, audit):
    """Call only after real receipts and requests are saved. Never pass targets to run_one."""
    result = audit(d, scene)
    if "failure" in d:
        return dict(audit=result, failure=d["failure"])
    gate = None
    if d["method"] == "linger":
        source = HERE / "portable" / "gates.json"
        check(digest(source) == "bc57289cc0112e6ecdb99626defe569f95fd92bc5144a664854456bf1ae9188e", "frozen upstream evidence")
        gate = json.loads(source.read_bytes()).get(grader["tag"](scene))
        check(gate and gate["input"] == grader["tag"](scene)
              and gate["commit"] == "baa163388559024af299922798d278209efe9f49"
              and gate["proof"] == "851d0eb07a92849316e74528f3ff3a4cb1444c92b43e17d4e09132c1c4213352",
              "upstream scene, revision and proof")
    grader["identity"](d, scene, gate)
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
