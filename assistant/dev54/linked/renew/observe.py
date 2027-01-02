"""A stronger standalone table, plus the original SDK driver for all other arms."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy

prior = runpy.run_path(str(Path(__file__).resolve().parents[1] / "observe.py"))


def collect(path, strategy, *, route="notify", group=True, method="focus"):
    if strategy != "renew":
        return prior["collect"](path, strategy, route=route, group=group, method=method)
    raw = path.read_bytes()
    scenarios = json.loads(raw)
    trials = {}
    for scene in scenarios:
        name, steps = scene["id"], scene["steps"]
        if name in trials or not 1 <= len(steps) <= 200:
            raise ValueError("Use unique IDs with 1 to 200 steps each")
        trials[name] = prior["table"](steps, "renew/simple.py")
    return dict(input=sha256(raw).hexdigest(), strategy=strategy, route=route,
                method=method, group=group, tick_ms=prior["TICK"], runs=trials, version=None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prior["save"](args.output, collect(args.input, "renew"))
