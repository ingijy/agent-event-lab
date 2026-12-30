"""Exercise the public checkout offline. Use --archive to require older captures too."""
import argparse
from pathlib import Path
import subprocess
import sys


def verify():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", action="store_true", help="also require historical evidence")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    steps = [
        ["-m", "framework.start"],
        ["-I", "-S", "evidence/score.py"],
        ["study/check.py"],
        *[["-m", "unittest", "discover", "-s", name] for name in ("study", "review", "tests")],
        ["-m", "eventlab", "compare"],
        ["-m", "eventlab.probes"],
        ["-m", "eventlab.pressure"],
        ["-m", "eventlab", "sweep"],
    ]
    if args.archive:
        steps.append(["-m", "experiments.recheck"])
    for step in steps:
        print("\n>>> python", *step, flush=True)
        subprocess.run([sys.executable, "-B", "-S", "-X", "utf8", *step], cwd=root, check=True)
    if not args.archive:
        print("Public checks only. See unittest skips for missing archives. Historical recheck not run.")


if __name__ == "__main__":
    verify()
