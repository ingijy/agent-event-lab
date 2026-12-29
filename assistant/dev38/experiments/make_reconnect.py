"""Generate a standalone lesson from independently checked evidence. No user data."""
import argparse
import hashlib
import json
from pathlib import Path

from .reconnect_views import inspect, valid, visible
from .run_reconnect import CONTROL_EDITS, MAIL, MAIL_EDITS, TIMES

ROOT = Path(__file__).resolve().parents[1]
LANES = {"mail": "来信", "control": "授权"}
CHOICES = (("log", 3, 294), ("snapshot", 37, 109), ("log", 39, 327))


def describe(page):
    log = "，".join(value for _, value in page.changes)
    if page.following:
        return (log or "空页") + "，还有下一页"
    head = page.end
    return (log or "当前为" + head.value) + " · 位置 " + str(head.position) + " · 本轮结束"


def history(row, index):
    return dict(line=index, mail=list(MAIL_EDITS[row["mail"]]), control=list(CONTROL_EDITS[row["control"]]),
                finished=TIMES[row["timing"]][-1])


def build():
    folder = ROOT / "evidence"
    p = folder / "reconnect.jsonl"
    views = inspect(p)
    rows = [json.loads(b) for b in p.read_bytes().splitlines()]
    examples = []
    for mode, i, j in CHOICES:
        pair = next(k for k in views[mode]["witnesses"] if k["needed"] == i)
        twin, split = pair["alternative"] or (pair["forbidden"], None)
        good, bad = rows[i-1], rows[j-1]
        view = visible(mode, good)
        if (j != twin or not valid(good) or valid(bad) or good["prior"] or bad["prior"]
                or view != visible(mode, bad, split)):
            raise ValueError("no longer an indistinguishable pair")
        examples.append(dict(mode=mode, observed=[[at, LANES[p.lane], describe(p)] for at, p in view],
                             good=history(good, i), bad=history(bad, j), changed=bool(split)))
    saved = json.loads((folder / "reconnect-summary.json").read_bytes())
    return dict(pairs=examples, original=MAIL, totals=saved["all"], digest=hashlib.sha256(p.read_bytes()).hexdigest())


def render():
    page = Path(__file__).with_name("reconnect.html").read_text(encoding="utf8")
    if page.count("__RECONNECT_DATA__") != 1:
        raise ValueError("unexpected template")
    payload = json.dumps(build(), ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return page.replace("__RECONNECT_DATA__", payload)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True, type=Path, help="new HTML file")
    args = ap.parse_args()
    page = render().encode("utf8")
    with args.out.open("xb") as f:
        f.write(page)
    print("created", args.out, len(page), "bytes")


if __name__ == "__main__":
    main()
