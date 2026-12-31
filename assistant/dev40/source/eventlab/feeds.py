"""No evaluator imports. Input files contain observations only."""

import csv
import hashlib
import json
import re
import subprocess
from pathlib import Path

from .domain import Event

DATA = Path(__file__).parent / "samples"
SCENES = ("change", "day", "rumour", "late", "withdraw", "quiet", "recovery",
          "two", "reopen", "flood", "dense", "race")
BOARD_SHA = "4ca6c0d7a3916b951ba43b8886e96c8717f01b80ea833ba67b0f8268b6e70914"


def board(ocr=False, path=DATA / "board.png"):
    if ocr:
        result = subprocess.run(
            ["tesseract", str(path.resolve()), "stdout", "-l", "eng", "--psm", "6"],
            capture_output=True, check=True, timeout=10,
        )
        text = result.stdout.decode()
    else:
        if hashlib.sha256(path.read_bytes()).hexdigest() != BOARD_SHA:
            raise ValueError("Cached OCR belongs to another image. Use --ocr.")
        text = (DATA / "board.txt").read_text(encoding="utf-8")
    return parse_board(text)


def parse_board(text, *, spaced=False, captured=0, available=0):
    """Keep source time independent of OCR completion. Never infer missing characters."""
    names = dict(NORTH="北门", SOUTH="南门", WEST="西门", EAST="东门")
    pattern = r"OPEN DAY\s+(NORTH|SOUTH|WEST|EAST) GATE\s+REV (\d+)"
    if spaced:
        def word(s):
            return r"[ \t]*".join(s)
        gates = "(" + "|".join(map(word, names)) + ")"
        pattern = r"\s+".join((word("OPEN"), word("DAY"), gates, word("GATE"), word("REV"), r"([0-9]+)"))
    match = re.fullmatch(pattern, text.strip())
    if not match:
        raise ValueError("Unrecognized calendar layout, refusing to guess")
    gate = "".join(match[1].split())
    return Event(available, "screen", "gate", int(match[2]), names[gate], issued=captured)


def read_events(path):
    events = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            event = Event(**json.loads(line))
            if events and event.at < events[-1].at:
                raise ValueError("arrival times must be non-decreasing")
            events.append(event)
        except (ValueError, TypeError) as err:
            raise ValueError(f"{path.name}:{line_no}: {err}") from err
    return events


def probe():
    with (DATA / "probe.csv").open(encoding="utf-8", newline="") as f:
        return [Event(int(t), "probe", "case", int(s), v) for t, s, v in csv.reader(f)
                if t != "at"]


def noise(n, duplicate):
    if not 0 <= n <= 5000 or duplicate not in (0, 50, 90):
        raise ValueError("burst size 0..5000 and repeat ratio 0, 50 or 90")
    distinct = max(1, n - (n * duplicate // 100))
    for i in range(n):
        k = i % distinct
        yield Event(10 + 150 * i // n, "group", f"post-{k}", 1, f"展台进度 {k+1}",
                    issued=10 + 150 * k // n)


def stream(scene="change", *, burst=60, duplicate=50, ocr=False):
    """Build the public scenarios. Only 'change' and 'flood' inject group chatter."""
    if scene not in SCENES:
        raise ValueError(scene)
    initial = board(ocr)
    north = Event(130, "organizer", "gate", 1, "北门")
    ask = Event(155, "chat", "question", 1, "现在去哪个门？")
    mention = "@我 请确认演示清单"
    events = {
        "day": [initial, Event(1800, "inbox", "paper", 1, mention)],
        "rumour": [initial, Event(130, "group", "gate", 1, "北门"), ask],
        "late": [initial, Event(130, "organizer", "gate", 1, "北门", issued=-100)],
        "withdraw": [initial, Event(110, "organizer", "gate", 1, "取消")],
        "quiet": [initial, Event(100, "control", "preferences", 1, "只提醒设备异常"),
                  Event(230, "control", "preferences", 2, "恢复全部提醒")],
        "recovery": [Event(i*40, "probe", "case", i+1, v)
                     for i, v in enumerate(["33", "34", "33", "31", "28"])],
        "two": [Event(0, "inbox", "first", 1, mention),
                Event(30, "inbox", "second", 1, mention)],
        "reopen": [initial, Event(1500, "organizer", "gate", 1, "北门"),
                   Event(3100, "organizer", "gate", 2, "南门")],
        "flood": [Event(180, "inbox", "urgent", 1, "@我 样机演示提前，请到场"),
                  Event(190, "chat", "question", 1, "有新消息吗？")],
        "dense": [Event(i*20, "inbox", key, 1, "@我 " + text) for i, (key, text) in
                  enumerate(zip("abcd", ("确认访客名单", "带上样机", "查看签到表", "核对时间")))],
        "race": [initial, Event(350, "organizer", "gate", 1, "北门")],
    }
    if scene == "change":
        combined = [initial, *read_events(DATA / "office.jsonl"), *probe()]
    else:
        combined = events[scene]
    if scene in ("change", "flood"):
        combined.extend(noise(burst, duplicate))
    return sorted(combined, key=lambda e: e.at)
