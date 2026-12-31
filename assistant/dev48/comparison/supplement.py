"""Supplement a strict missing sensor alert using a single two-reading acknowledgement.
Read-only. No product, provider or SDK imports. Requires Python 3.10+.
"""
import argparse
import ast
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

INDEX = "60fe1b18cbb43daf2ee1bee077cb2fc6dce9805dcaf61c93f70a6d708034b35c"
SCORE = "7571652b7c476ed78a8fc7ee797dcf0c79d228809bd7b168a0a6dad647de599f"
AUDIT = "9b5f40446387a28331c763a99272d4e33f5e14564917cce8478e18afcd1908a3"


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def checked(path, expected):
    data = path.read_bytes()
    need(sha256(data).hexdigest() == expected, "hash mismatch: " + path.name)
    return data


def pure(path, digest):
    # Execute only the exact, reviewed stdlib scorer/auditor bytes. No run driver.
    scope = {"__name__": "offline_check"}
    exec(compile(checked(path, digest), path.name, "exec"), scope)
    return scope


def on_time(at, goal):
    return (type(at) is int and goal["earliest"]*1000 <= at <= goal["latest"]*1000
            and at < goal["expires"]*1000)


def binding(d, scene, goal, ack):
    """Return the first and latest samples of one unbroken low segment, or fail closed."""
    note, at = ack["note"], ack["ack_us"]
    i, end, meter = goal["row"], note["admitted"], scene["meter"]
    need(note["kind"] == "push" and note["label"] == "提醒"
         and set(note) == {"kind", "at", "label", "admitted", "text"}, "not plain alert")
    need(type(end) is int and i < end <= len(scene["steps"]), "admission")
    need(type(at) is int and type(note["at"]) is int and note["at"]*1000 <= at <= d["stop_us"],
         "ack clock")
    need(on_time(at, goal), "deadline or expiry")
    need(d["input_clock"][end-1]["accepted_us"] <= at, "ack before input")
    # No newer physical action may already have been accepted at receipt time.
    for step, clock in zip(scene["steps"][end:], d["input_clock"][end:], strict=True):
        if step[1] in ("sample", "open", "close"):
            need(clock["offered_us"] > at, "newer or concurrent input")
            break
    key = gen = first = current = None
    last_seq, last_time = 0, -1
    for j, (step, record) in enumerate(zip(scene["steps"][:end], d["ledger"][:end], strict=True), 1):
        op = step[1]
        if op not in ("open", "sample", "close"):
            continue
        e, f = record["event"], record["facts"]
        need(record["i"] == j and record["kind"] == f["kind"] == e["operation"] == op
             and e["source"] == "device" and e["key"] == "gauge" and e["at"] == e["submitted"]
             and f["at"] == step[0] and e["at"] <= note["at"], "device provenance")
        need(all(f[k] == meter[k] for k in ("name", "field", "unit", "low", "ttl_ms")), "meter")
        need(type(e["generation"]) is int and e["generation"] == f["generation"], "generation")
        if op == "open":
            need(gen is None and e["seq"] == 0, "open")
            key, gen, last_seq, last_time = e["key"], e["generation"], 0, -1
            first = current = None
            continue
        need(key == e["key"] and gen == e["generation"], "connection")
        if op == "close":
            need(step[2] == gen, "close")
            key = gen = first = current = None
            continue
        fields = ("generation", "seq", "sample_ms", "value")
        need(all(type(e[k]) is int and type(f[k]) is int for k in fields)
             and [e[k] for k in fields] == [f[k] for k in fields] == step[2:], "sample identity")
        seq, sample, value = step[3:]
        need(seq == last_seq+1 and last_time < sample <= e["at"] and 0 <= value <= meter["maximum"],
             "sample order or range")
        last_seq, last_time = seq, sample
        if value > meter["low"]:
            first = current = None
        else:
            current = dict(row=j, seq=seq, sample=sample, value=value)
            first = first or current
    need(first and current and first["row"] == i and current["row"] > i, "not one low segment")
    need(goal["expires"] == first["sample"]+meter["ttl_ms"], "expiry binding")
    need((first["sample"], first["value"], meter["unit"]) == (goal["sample"], goal["value"], goal["unit"])
         and current["sample"]*1000 <= at < (current["sample"]+meter["ttl_ms"])*1000, "sample or freshness")
    name, field, unit = (re.escape(meter[k]) for k in ("name", "field", "unit"))
    def reading(r):
        return rf"{r['value']}\s*{unit}\s*[,，]\s*采样于\s*{r['sample']}\s*ms[。.]"
    frame = (rf"{name}\s*[,，]\s*{field}偏低\s*[,，]\s*当前为\s*{reading(current)}"
             rf"\s*本段首个低值为\s*{reading(first)}")
    need(re.fullmatch(frame, note["text"].strip()), "not an exact paired reading")
    return dict(first=first, current=current, generation=gen, device=key, unit=meter["unit"],
                ack_us=at, wait_us=at-goal["earliest"]*1000, latest_ms=goal["latest"],
                expires_ms=goal["expires"], text=note["text"])


def variants(d, scene, goal, ack):
    """Change only in-memory data at the evidence boundary. Never touch the scored files."""
    first = goal["row"]-1
    tests = {}
    def test(name, mutate, expect=False):
        trial, a = deepcopy(d), deepcopy(ack)
        mutate(trial, a, a["note"])
        try:
            binding(trial, scene, goal, a)
            matched = True
        except (KeyError, ValueError):
            matched = False
        need(matched == expect, "variant " + name)
        tests[name] = "recognized" if matched else "not_credited"
    text = ack["note"]["text"]
    head, tail = re.split(r"(?<=[。.])\s*(?=本段首个低值)", text)
    def wording(name, value, expect=False):
        test(name, lambda d,a,n: n.update(text=value), expect)
    wording("spacing", head+" "+tail, True)
    wording("clause_order", tail+head)
    wording("mention", "有人转述"+text)
    wording("only_current", head)
    wording("other_device", "另一台"+text)
    wording("wrong_unit", head+tail.replace(goal["unit"], "其他单位"))
    wording("wrong_first_value", head+tail.replace("为", "为1", 1))
    wording("wrong_current_value", head.replace("当前为", "当前为1", 1)+tail)
    wording("wrong_first_time", head+re.sub(r"[0-9]+(?=\s*ms)", str(goal["sample"]+1), tail))
    wording("wrong_current_time", re.sub(r"[0-9]+(?=\s*ms)", str(goal["sample"]), head)+tail)
    wording("wrong_current_unit", head.replace(goal["unit"], "其他单位")+tail)
    wording("missing_unit", head+tail.replace(goal["unit"], ""))
    wording("only_first", tail)
    wording("joined_disclaimer", text+"此值不属于该设备。")
    test("mail", lambda d,a,n: n.update(reference="R", mail_status="current"))
    test("answer", lambda d,a,n: n.update(kind="answer", input_seq=1))
    test("before_current", lambda d,a,n: n.update(admitted=goal["row"]))
    test("past_deadline", lambda d,a,n: a.update(ack_us=goal["latest"]*1000+1))
    test("expired", lambda d,a,n: a.update(ack_us=goal["expires"]*1000))
    test("other_source", lambda d,a,n: d["ledger"][first]["event"].update(source="inbox"))
    test("other_key", lambda d,a,n: d["ledger"][first]["event"].update(key="other"))
    test("other_epoch", lambda d,a,n: d["ledger"][first]["event"].update(generation=-1))
    test("bad_seq", lambda d,a,n: d["ledger"][first]["event"].update(seq=0))
    test("missing_proof", lambda d,a,n: d["ledger"][first].pop("facts"))
    # Separate the deadline edge from freshness so a late check cannot hide a TTL bug.
    edge = goal["latest"]*1000
    fresh = dict(goal, expires=goal["latest"]+1)
    expired = dict(goal, expires=goal["latest"])
    for name, point, rule, expect in (("at_deadline", edge, fresh, True),
                                     ("over_by_us", edge+1, fresh, False),
                                     ("last_fresh_us", edge-1, expired, True),
                                     ("at_expiry", edge, expired, False)):
        need(on_time(point, rule) == expect, "clock edge " + name)
        tests[name] = "in_window" if expect else "out_of_window"
    return tests


def inspect(d, scene, truth, grader, audit, test=False, frozen=None):
    need(d["scene"] == scene["id"] == truth["id"] and d["input"] == grader["tag"](scene)
         and truth.get("input", d["input"]) == d["input"], "scene identity")
    need("failure" not in d and len(d["receiver"]) == d["summary"]["visible"], "incomplete receiver")
    need(sum(a["note"]["kind"] == "push" for a in d["receiver"]) == d["summary"]["alerts"],
         "incomplete pushes")
    strict = grader["score"](d, scene, truth)
    m = strict["metrics"]
    if frozen is not None:
        need(m == frozen, "strict score mismatch")
    out = dict(live=d["live"], original={k:m[k] for k in ("ok","alerts","missed","late","extra","unsafe",
                                                         "owner","no_answer","wrong")}, findings=[])
    missing = [g for g in strict["details"] if g["kind"] == "sensor" and g["outcome"] == "missing"]
    if not missing:
        return out
    timing = audit(d, scene)
    need(timing["clock_ok"] and timing["same_speed"] and m["input_valid"], "clock or ingress uncertain")
    unsafe = {i for i, _ in strict["unsafe"]}
    taken = set()
    for item in missing:
        targets = [t for t in truth["targets"] if t["kind"] == "sensor" and t["row"] == item["row"]]
        need(len(targets) == 1, "ambiguous target")
        goal = targets[0]
        found = []
        for j in strict["extra"]:
            if j in unsafe or j in taken:
                continue
            try:
                found.append((j, binding(d, scene, goal, d["receiver"][j])))
            except (KeyError, TypeError, ValueError, IndexError):
                continue
        entry = dict(row=item["row"], original="missing", evidence="unknown")
        if len(found) == 1:
            j, proof = found[0]
            taken.add(j)
            entry.update(evidence="paired", ack_index=j, **proof)
            if test:
                entry["variants"] = variants(d, scene, goal, d["receiver"][j])
        elif found:
            entry["reason"] = "multiple matching receipts"
        out["findings"].append(entry)
    out["explained_pairs"] = len(taken)
    out["unexplained"] = dict(missed=m["missed"]-len(taken), extra=m["extra"]-len(taken))
    return out


def run(args):
    root = args.comparison.resolve()
    grader = pure(root/"portable/score.py", SCORE)
    audit = pure(root/"B/audit.py", AUDIT)["audit"]
    if args.raw:
        run_bytes, scene_bytes, truth_bytes = (p.read_bytes() for p in args.raw)
        report = inspect(json.loads(run_bytes), json.loads(scene_bytes), json.loads(truth_bytes),
                         grader, audit, args.test)
        return dict(run_sha256=sha256(run_bytes).hexdigest(), **report)
    index = json.loads(checked(root/"offline/index.json", INDEX))
    anchor = lambda name: checked(root/name, index["anchors"][name])
    # Read the mapping as literals. Never import or run the comparison driver.
    tree = ast.parse(anchor("joint.py"))
    cases = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                 and getattr(n.targets[0], "id", None) == "BUNDLE")
    findings, reviewed = {}, 0
    for label, item in index["runs"].items():
        if not item["metrics"]["missed"]:
            continue
        raw = json.loads(checked(root/"offline"/(label+".json"), item["sha"]))
        scene, truth = (json.loads(anchor(k)) for k in cases[item["case"]])
        need((raw["wheel"], raw["method"], raw["slots"], raw["live"])
             == (index["wheel"], item["method"], item["slots"], False), "run identity")
        report = inspect(raw, scene, truth, grader, audit, args.test, item["metrics"])
        reviewed += 1
        if report["findings"]:
            findings[label] = report
    return dict(index_runs=len(index["runs"]), strict_missed_runs_checked=reviewed, sensor_runs=findings,
                original_sensor_misses=sum(len(r["findings"]) for r in findings.values()),
                explained_pairs=sum(r["explained_pairs"] for r in findings.values()))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("comparison", nargs="?", type=Path, default=Path(__file__).resolve().parent)
    ap.add_argument("--raw", nargs=3, type=Path, metavar=("RUN", "SCENE", "TRUTH"))
    ap.add_argument("--test", action="store_true", help="exercise in-memory variants of paired receipts")
    try:
        answer = run(ap.parse_args())
    except (ValueError, OSError, TypeError, IndexError, KeyError, StopIteration) as error:
        print(json.dumps({"evidence":"unknown", "error":str(error) if isinstance(error, ValueError)
                           else type(error).__name__}))
        sys.exit(1)
    print(json.dumps(answer, ensure_ascii=False, allow_nan=False, indent=2))
