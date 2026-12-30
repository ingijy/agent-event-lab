"""Time the public fixture with an existing local Windows recognizer. Never capture a screen."""
import argparse
import json
import math
from pathlib import Path
from statistics import median
import subprocess
import time

from eventlab.domain import Event, State
from eventlab.feeds import BOARD_SHA, parse_board
from eventlab.runtime import simulate
from .analyze_roles import check
from .record import write_line

SCRIPT = Path(__file__).with_name("board_ocr.ps1")


def decode(value, spaced):
    try:
        x = parse_board(value, spaced=spaced)
        return (x.value, x.seq)
    except ValueError:
        return None


def counterexample(text, lag, preserve):
    card = parse_board(text, spaced=True, captured=0 if preserve else lag, available=lag)
    events = [card, Event(130, "organizer", "gate", 1, "北门"), Event(155, "chat", "q", 1, "去哪个门？")]
    events.sort(key=lambda e: e.at)
    run = simulate(events, method="hybrid", service=350, facts=True)
    state = State()
    for e in events:
        state.apply(e)
    return (run["chats"][0]["answer"], state.context("集合地点"), [n["display"] for n in run["notifications"]])


def collect(path):
    with path.open("x", encoding="utf-8", newline="\n") as f:
        for run in range(3):
            start = time.perf_counter()
            result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(SCRIPT),
                                     "-Count", "5"], capture_output=True, timeout=30)
            elapsed = (time.perf_counter() - start) * 1000
            records = [json.loads(line) for line in result.stdout.decode("utf-8-sig").splitlines()]
            write_line(f, process=run, wall_ms=elapsed, returncode=result.returncode, records=records)
            check(result.returncode == 0 and len(records) == 5, "recognition failed")


def analyze(path):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    check([r["process"] for r in rows] == list(range(3)), "missing process")
    for r in rows:
        check(r["returncode"] == 0 and [s["iteration"] for s in r["records"]] == list(range(5)), "bad trial")
    records = [s for r in rows for s in r["records"]]
    for s in records:
        check(s["language"] == "zh-Hans-CN" and s["sha256"] == BOARD_SHA, "recognizer or source changed")
        stages = [s[k] for k in ("opened_ms", "decoded_ms", "recognizer_ms")]
        check(math.isclose(sum(stages), s["elapsed_ms"]) and min(stages) >= 0, "bad clock")
    for spaced in (False, True):
        results = [decode(s["text"], spaced) for s in records]
        print("spaced", spaced, "correct", results.count(("南门", 8)), "rejected", results.count(None),
              "wrong", sum(v not in (None, ("南门", 8)) for v in results))
    print("total per process ms", [round(r["wall_ms"], 2) for r in rows])
    print("setup ms", [round(s["setup_ms"], 2) for s in records if s["iteration"] == 0])
    for cold in (True, False):
        group = [s for s in records if (s["iteration"] == 0) == cold]
        for k in ("opened_ms", "decoded_ms", "recognizer_ms", "elapsed_ms"):
            xs = [s[k] for s in group]
            print("first" if cold else "warm", k, "min/median/max", *(round(f(xs), 3) for f in (min, median, max)))
        for setup in ((False, True) if cold else (False,)):
            comparisons = []
            for s in group:
                if decode(s["text"], True) != ("南门", 8):
                    continue
                lag = math.ceil(s["elapsed_ms"] + (s["setup_ms"] if setup else 0))
                comparisons.append((lag, *(counterexample(s["text"], lag, p) for p in (True, False))))
            print("including setup", setup, "usable", len(comparisons), "delays", [x[0] for x in comparisons])
            for i in (1, 2):
                print("preserve" if i == 1 else "replace", "answer/final/delivery different from north",
                      sum(x[i][0] != "集合地点为北门。" for x in comparisons),
                      sum(x[i][1] != "集合地点为北门。" for x in comparisons),
                      sum(x[i][2] != ["集合地点为北门"] for x in comparisons))
    good = next((s["text"] for s in records if decode(s["text"], True) == ("南门", 8)), None)
    if good:
        for lag in (129, 130, 131):
            print(lag, *(counterexample(good, lag, p) for p in (True, False)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.run:
        collect(args.file)
    analyze(args.file)
