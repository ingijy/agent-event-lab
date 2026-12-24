"""Reproduce the local, network-free study in a clean checkout."""
import subprocess
import sys
from pathlib import Path


def verify():
    here = Path(__file__).resolve().parent
    steps = [
        ["-m", "unittest", "discover", "-s", "study"],
        ["-m", "unittest", "discover", "-s", "tests"],
        ["study/check.py"],
        ["-m", "eventlab", "compare"],
        ["-m", "eventlab.probes"],
        ["-m", "eventlab.pressure"],
        ["-m", "eventlab", "sweep"],
    ]
    for step in steps:
        print("\n>>> python", *step, flush=True)
        subprocess.run([sys.executable, "-B", *step], cwd=here, check=True)


if __name__ == "__main__":
    verify()
