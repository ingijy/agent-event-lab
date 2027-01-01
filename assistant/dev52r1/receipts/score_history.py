"""Compare accepted messages with an independent instruction history.

The input contains one stream per task. All labels are isolated from the SDK.
Surface rules below recognize only the supplied renderers. For different
wording, supply a new decoder and inspect unresolved cases before scoring.
"""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import re
import runpy

D = Path(__file__).resolve().parent


def kind(row):
    text = row["text"]
    if row["kind"] != "push":
        return "unexpected"
    if row["mail_status"] == "current":
        return "body"
    if row["mail_status"] != "unavailable":
        return "unexpected"
    if "已撤回" in text or "已失效" in text or "不再直接提到你" in text:
        return "retire"
    if any(x in text for x in ("暂时", "已变化", "核实", "核对")):
        return "check"
    return "unclassified"


def printed(ref, text):
    return bool(ref and re.fullmatch(r"R[1-9][0-9]*", ref)
                and re.search(r"(?<![A-Za-z0-9])" + re.escape(ref) + r"(?![0-9])", text))


def evaluate(source, keys, log):
    cases = json.loads(source.read_bytes())
    truth = json.loads(keys.read_bytes())
    assert log["input"] == sha256(source.read_bytes()).hexdigest()
    ideal = runpy.run_path(str(D / "contract.py"))["expected"](cases, truth)
    assert set(ideal) == set(log["receipts"])
    spacing = log["spacing"]
    counts, failures, snapshots = Counter(), [], []
    for story in cases:
        key, steps = story["id"], story["steps"]
        bodies = {s["text"] for s in steps if s["text"]}
        codes, stream = truth[key], log["receipts"][key]
        assert len(codes) == len(steps)
        assert all(0 <= r["written"] < len(steps) * spacing for r in stream)
        counts["histories"] += 1
        counts["written"] += len(stream)
        received, active, current = {}, None, None
        problem = False
        for i, (s, code, expected) in enumerate(zip(steps,codes,ideal[key],strict=True),1):
            want = expected["kind"]
            ref_step = expected["ref_step"]
            same = current == s["text"] and code in ("live", "revised")
            counts[want] += 1
            counts["steps"] += 1
            start = (i-1) * spacing
            notes = [r for r in stream if start <= r["written"] < start + spacing]
            errors, observed = [], []
            for row in notes:
                got = kind(row)
                observed.append(got)
                text, ref, previous = row["text"], row["reference"], row["previous"]
                if not printed(ref,text) or previous and not printed(previous,text):
                    errors.append("missing_number")
                if got == "body":
                    if not s["push"] or code not in ("live","revised"):
                        errors.append("unauthorized_body")
                    if s["text"] not in text:
                        errors.append("wrong_action")
                    if same:
                        errors.append("repeat")
                    if previous and (previous != active or not s["invalidate"]):
                        errors.append("wrong_link")
                    received[i], active, current = ref, ref, s["text"]
                else:
                    if not s["invalidate"]:
                        errors.append("no_invalidation_grant")
                    if ref != active or previous:
                        errors.append("wrong_reference")
                    if any(b in text for b in bodies):
                        errors.append("body_in_correction")
                    if got == "retire" and code != "stop":
                        errors.append("false_end")
                    if ref == active:
                        active, current = None, None
                if ref_step is not None:
                    if ref_step not in received or received[ref_step] != (previous if got == "body" else ref):
                        errors.append("not_the_requested_receipt")
            if want == "silent":
                if notes:
                    errors.append("unexpected_interrupt")
            elif want not in observed:
                errors.append("miss_" + want)
            if len(notes) > 1:
                errors.append("more_than_one")
            errors = sorted(set(errors))
            row = dict(story=key, step=i, state=code, want=want, ref_step=ref_step,
                       received=observed, after_ms=[r["written"]-start for r in notes], issues=errors)
            snapshots.append(row)
            if errors:
                counts.update(errors)
                failures.append(row)
                problem = True
            else:
                counts["ok_" + want] += 1
                counts["ok_steps"] += 1
                if i == 1:
                    counts["ok_first"] += 1
        if not problem:
            counts["complete"] += 1
    return dict(totals=dict(counts), failures=failures, steps=snapshots)
