"""Compare trusted, extracted Agent Event Lab releases offline (Python 3.10+)."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

SCENES = set("brief quiet sound shadow new fresh radio novel".split())
FIELDS = "prompt expected_alerts extra pushes owner missing late unsafe invalid tokens event_calls reached".split()


def read(root):
    folder = Path(root).resolve() / "comparison"
    # Each release verifier checks its own manifest, wheel and raw captures.
    output = subprocess.check_output(
        [sys.executable, "-I", "-B", "-S", "-X", "utf8", "verify_live.py", "--json"],
        cwd=folder, encoding="utf8")
    data = json.loads(output)["live8"]
    score = (folder / "portable/score.py").read_bytes()
    code = re.sub(rb'(?m)^WHEEL="[0-9a-f]{64}"$', b'WHEEL=""', score)
    return data, hashlib.sha256(code).hexdigest()


def compare(old, new):
    (a, sa), (b, sb) = old, new
    if sa != sb or a["model"] != b["model"]:
        raise ValueError("model or portable scorer changed")
    rows = []
    for data in (a, b):
        if set(data["slots"]) != {"1", "2"}:
            raise ValueError("missing or unexpected concurrency")
    for slot in ("1", "2"):
        left, right = [d["slots"][slot]["details"] for d in (a, b)]
        if set(left) != SCENES or set(right) != SCENES:
            raise ValueError("core scenes changed")
        for scene in sorted(SCENES):
            x, y = left[scene], right[scene]
            if set(x) != set(y) or len(x) != 6:
                raise ValueError("methods changed")
            inputs = {r["input"] for group in (x, y) for r in group.values()}
            if len(inputs) != 1 or not all(inputs):
                raise ValueError("input changed: " + scene)
            for method in ("focus", "simple", "direct"):
                u, v = x[method], y[method]
                if not all(r["comparable"] for r in (u, v)):
                    raise ValueError("input audit failed: " + scene)
                changes = {k: [u[k], v[k]] for k in FIELDS if u[k] != v[k]}
                rows.append((slot, scene, method, changes))
    return rows


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python compare_releases.py OLD_DIR NEW_DIR (trusted packages only)")
    old, new = map(read, sys.argv[1:])
    rows = compare(old, new)
    for slot, scene, method, changes in rows:
        if changes:
            print(slot, scene, method, changes)
    for name, (data, _) in zip(("old", "new"), (old, new)):
        for slot, run in data["slots"].items():
            for method in ("focus", "simple", "direct"):
                r = run["summary"][method]
                print(name, slot, method, "timely", r["prompt"], "extra", r["extra"],
                      "owner", r["owner"], "tokens", r["tokens"], "joint", r["jointly_passed"])
    print("Changed rows:", sum(bool(row[-1]) for row in rows), "/", len(rows))
