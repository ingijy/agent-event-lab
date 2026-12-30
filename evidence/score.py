"""Recompute from received messages, complete local model streams and the frozen criteria."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent


def read(name):
    return json.loads((HERE/name).read_bytes())


def collect():
    if not __debug__:
        raise RuntimeError("Use normal Python without -O")
    files = read("inputs.json")
    for name, digest in files.items():
        assert (HERE/name).resolve().is_relative_to(HERE)
        assert sha256((HERE/name).read_bytes()).hexdigest() == digest, name
    cases = {n: runpy.run_path(str(HERE/(n + ".py")))["audit"] for n in
             ("reassign", "reading", "resume", "busy")}
    summary = {"ownership": {}, "requests": {}, "resumed": {}, "busy": {}}
    for release in read("versions.json"):
        label = "dev" + str(release)
        data = read("raw/" + label + "-C.json")
        receipt = cases["reassign"](data)
        summary["ownership"][label] = {k: receipt[k] for k in (
            "ok", "failures", "resume_links", "errors", "violations", "total", "passed")}
        measurements = read("raw/" + label + "-C2.json")
        report = cases["reading"](measurements)
        summary["requests"][label] = {k: report[k] for k in (
            "counts", "problems", "review", "restricted_number_hits", "total", "turns")}
        rows = {}
        for name in ("resume", "repause", "urgent_idle", "urgent"):
            sample = read("raw/" + label + "-" + name + ".json")
            score = cases["resume"](sample)
            rows[name] = {k: score[k] for k in (
                "initial", "received", "expected", "issues", "overlap", "urgent",
                "inflight", "new_after_accept", "after_effect", "false_ids", "contents", "duplicate", "calls")}
        summary["resumed"][label] = rows

    for name, item in read("sessions.json").items():
        trial = read("raw/" + name + ".json")
        score = cases["busy"](trial)
        usage = [call.get("usage") for call in trial["calls"]]
        known = [sum(u) for u in usage if type(u) is list and len(u)==2 and
                 all(type(v) is int and v>=0 for v in u)]
        assert trial["slots"] == item["slots"]
        summary["busy"][name] = dict(**item, calls=len(usage), known=sum(known),
            unknown=len(usage)-len(known), total=sum(known) if len(usage)==len(known) else None,
            received=[a["delivered_exact"] for a in score["answers"]], errors=trial["errors"],
            foreground={field: {k: score[field][k] for k in
                        ("lag_us","timely","full_fragments","busy_ok","correct","authorized","explicit","count")
                        if k in score[field]} for field in ("narrow","query","urgent","restore","late")},
            **{k:score[k] for k in ("intake","common_us","quiet","busy","continued","complete",
                                      "unexpected_indices","extra_push_indices")})
    return summary


if __name__ == "__main__":
    results = collect()
    if sys.argv[1:] == ["--json"]:
        print(json.dumps(results, ensure_ascii=False, sort_keys=True))
    else:
        expected = read("summary.json")
        assert results == expected, "Results differ from the accompanying summary"
        for name, block in results.items():
            print(name, json.dumps(block, ensure_ascii=False, indent=2))
        print("已复算记录中的成功、退步与失败。没有重跑模型。")
