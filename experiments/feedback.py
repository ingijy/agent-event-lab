"""Review one voluntary export from the public example. Does not modify labels or save votes."""
import argparse
import json
from pathlib import Path

from .make_review import dataset

FIELDS = {"profile", "message", "value", "after_reveal"}


def require(condition):
    if not condition:
        raise ValueError("invalid export or different example")


def unique(items):
    result = dict(items)
    require(len(result) == len(items))
    return result


def review(raw, example):
    require(isinstance(raw, dict) and set(raw) == {"public_input", "version", "entries"})
    require(type(raw["version"]) is int and raw["version"] == 1 and raw["public_input"] == example["digest"])
    n = len(example["messages"])
    entries = raw["entries"]
    require(isinstance(entries, list) and 1 <= len(entries) <= n * 2)
    seen, earlier = set(), {}
    revealed = unsure = 0
    for e in entries:
        require(isinstance(e, dict) and set(e) == FIELDS)
        p, i = e["profile"], e["message"]
        require(type(p) is int and p in (1, 2) and type(i) is int and 1 <= i <= n)
        require((p, i) not in seen and type(e["after_reveal"]) is bool
                and e["value"] in ("yes", "no", "unsure"))
        seen.add((p, i))
        if e["after_reveal"]:
            revealed += 1
        elif e["value"] == "unsure":
            unsure += 1
        else:
            earlier[p - 1, i - 1] = e["value"] == "yes"
    diffs, contrasts = [], []
    for (p, i), want in sorted(earlier.items()):
        if (i in example["need"][p]) != want:
            diffs.append([p + 1, i + 1])
        if p == 0 and (1, i) in earlier and earlier[1, i] != want:
            contrasts.append(i)
    comparisons = {}
    for name in ("each", "window", "ready", "screen"):
        missed, unwanted, filtered = [], [], []
        for (p, i), want in sorted(earlier.items()):
            d = example["trials"][f"{p}-8b-vote-{name}"]["decisions"][i]
            if want and d["alert"] is None:
                missed.append([p + 1, i + 1])
                if "in_batch" not in d:
                    filtered.append([p + 1, i + 1])
            if not want and d["alert"] is not None:
                unwanted.append([p + 1, i + 1])
        wrong = {i for p, i in missed + unwanted}
        comparisons[name] = dict(wanted_but_missing=missed, unwanted_but_sent=unwanted,
                                 wanted_but_filtered=filtered,
                                 both_match=sum(i + 1 not in wrong for i in contrasts))
    return dict(unanswered=2*n - len(entries), after_reveal=revealed, unsure_before_reveal=unsure,
                determinate=len(earlier), wanted=sum(earlier.values()), different_from_reference=diffs,
                opposite_role_pairs=len(contrasts), recorded_8b_vote=comparisons)


def load_export(path):
    with path.open("rb") as stream:
        content = stream.read(16385)
    require(len(content) <= 16384)
    return review(json.loads(content.decode("utf-8-sig"), object_pairs_hook=unique), dataset())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(load_export(args.file), indent=2))
    except (ValueError, OSError, RecursionError):
        parser.error("无法核对文件，请确认是同一教学页完整导出的 JSON。")
