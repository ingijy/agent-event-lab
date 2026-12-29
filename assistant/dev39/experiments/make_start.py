"""Build a local start page from real routing code, or review one voluntary synthetic exercise."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

from eventlab.attention import ALLOW, QUIET, AttentionEngine, MarkedMail
from eventlab.domain import Event
from eventlab.runtime import simulate_engine
from .record import fingerprint

STORY = "你在准备明天的演示，想专心工作半小时。以下是六件相互独立的事。"
MAIL = (
    Event(10, "inbox", "a", 1, "@我 请在五分钟内确认交接单。"),
    MarkedMail(20, "inbox", "b", 1, "@我 已经核对，不用处理。"),
    Event(30, "group", "c", 1, "@我 会议室临时换到二楼，十分钟后开始。"),
    MarkedMail(40, "inbox", "d", 1, "@我 门卫请你接听值班电话。"),
    Event(50, "inbox", "e", 1, "@我 已经核对，不用处理。"),
    MarkedMail(60, "inbox", "f", 1, "@我 请在五分钟内确认交接单。"),
)
OPTIONS = ("now", "list", "unsure")


def dataset():
    items = [asdict(m) for m in MAIL]
    views = {}
    for rule, command in (("quiet", QUIET), ("allow", ALLOW)):
        engine = AttentionEngine()
        outputs = simulate_engine([Event(0, "control", "prefs", 1, command), *MAIL], engine)
        refs = [item["ref"] for item in outputs["listed"]]
        if (refs != list(range(1, len(items)+1)) or outputs["calls"]
                or any(engine.by_ref[i].text != item.value or engine.by_ref[i].read_at is not None
                       for i, item in enumerate(MAIL, 1))):
            raise ValueError("unexpected delivered versions or model work")
        views[rule] = [n["ref"] for n in outputs["notifications"]]
    return dict(story=STORY, digest=fingerprint([STORY, items, views]), items=items, views=views)


def review(raw):
    source = dataset()
    if (not isinstance(raw, dict) or set(raw) != {"version", "fixture", "choices"}
            or type(raw["version"]) is not int or raw["version"] != 1 or raw["fixture"] != source["digest"]
            or not isinstance(raw["choices"], list) or len(raw["choices"]) != len(MAIL)
            or not all(x in OPTIONS for x in raw["choices"])):
        raise ValueError("unknown preference exercise or malformed export")
    choices = list(enumerate(raw["choices"], 1))
    result = {"unsure": [i for i, choice in choices if choice == "unsure"]}
    for name, pushed in source["views"].items():
        result[name] = dict(wanted_but_listed=[i for i, x in choices if x == "now" and i not in pushed],
                            unwanted_push=[i for i, x in choices if x == "list" and i in pushed])
    return result


def render():
    page = Path(__file__).with_name("start.html").read_text(encoding="utf-8")
    if page.count("__RECIPIENT__") != 1:
        raise ValueError("missing data position")
    payload = json.dumps(dataset(), ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return page.replace("__RECIPIENT__", payload)


def build(directory):
    from . import make_review, make_live, make_slot
    pages = {"开始体验": render(), "提醒实验室": make_review.render(),
             "实时时序实验": make_live.render(), "单槽调度实验": make_slot.render()}
    directory.mkdir()
    for name, page in pages.items():
        with (directory / (name+".html")).open("x", encoding="utf-8", newline="\n") as f:
            f.write(page)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    modes = p.add_mutually_exclusive_group(required=True)
    modes.add_argument("--directory", type=Path, help="write all four pages into a new directory")
    modes.add_argument("--out", type=Path, help="only the entry, next to the other three Chinese filenames")
    modes.add_argument("--feedback", type=Path, help="check one manually exported file")
    args = p.parse_args()
    if args.feedback:
        from .feedback import unique
        if not args.feedback.is_file() or args.feedback.stat().st_size > 4096:
            raise ValueError("expected a small exported file")
        print(json.dumps(review(json.loads(args.feedback.read_bytes(), object_pairs_hook=unique)), indent=2))
    elif args.directory:
        build(args.directory)
    else:
        page = render()
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            f.write(page)
