"""Rerun the declared moving-source case. Only the session option differs."""
from functools import partial
from hashlib import sha256
from pathlib import Path
import json
import runpy
import sys

from eventlab.session import Session

HERE = Path(__file__).resolve().parent
DRIVER = HERE / "moving.py"
PIN = "6985ab3b52320de121fcf575f53719f4be9555de5a731e59cc89957cda4264ac"


def run():
    if DRIVER.resolve() != DRIVER or sha256(DRIVER.read_bytes()).hexdigest()!=PIN:
        raise ValueError("moving case changed")
    driver = runpy.run_path(str(DRIVER))["run"]
    if driver.__globals__["Session"] is not Session:
        raise RuntimeError("different session")
    driver.__globals__["Session"] = partial(Session, group_resume=True)
    record = driver()
    record["group_resume"] = True
    record["driver"] = PIN
    return record


if __name__ == "__main__":
    if not sys.flags.isolated or not sys.dont_write_bytecode or not __debug__:
        raise SystemExit("python -I -B -X utf8 grouped.py")
    print(json.dumps(run(),ensure_ascii=False,separators=(",",":")))
