"""Run the preregistered second corpus with identical initial warmup. Never reads labels."""
import argparse
from pathlib import Path
from types import SimpleNamespace

from .corpus import inputs
from .run_roles import run

DIGEST = "4656935abdddd211f51a56ede08529611e8bcfa8cb586dffa5e98fcc1c9c734e"
SESSIONS = (("forward", 1), ("reverse", 1), ("dual", 2))
POLICIES = ("each", "window", "screen", "one", "two")
FORMATS = ("vote", "owner")


def plan(case, reverse=False):
    offset = case % len(POLICIES)
    sequence = POLICIES[offset:] + POLICIES[:offset]
    pairs = [(p, f) for j, p in enumerate(sequence)
             for f in (FORMATS[::-1] if (case + j) % 2 else FORMATS)]
    if reverse:
        pairs.reverse()
    if case == 0:
        pairs.insert(0, ("idle", "vote"))
    return pairs


def main(root):
    source = root / "inputs.json"
    data, digest = inputs(source)
    if digest != DIGEST or len(data) != 3 or any(len(s["messages"]) != 24 for s in data):
        raise ValueError("unexpected transfer data")
    if any((root / f"{name}.jsonl").exists() for name, _ in SESSIONS):
        raise FileExistsError("choose a fresh directory with the frozen inputs")
    for name, slots in SESSIONS:
        print("session", name, flush=True)
        args = SimpleNamespace(inputs=source, out=root / f"{name}.jsonl", model="llama3.1:8b",
                               slots=slots, rounds=1, gap=30, device="cuda", protocol=name,
                               warm_protocol="index")
        run(args, plan=lambda case: plan(case, name == "reverse"), ceiling=666)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    main(p.parse_args().root)
