"""Offline. Only the two published dev7 sessions and the pinned, pure-Python trial validator."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys


SEALS = ("4f764c3dcaef3cc087bead72d26ab9855f7011dc33dbdce57836e125992e7357",
         "870322bb1207590650c7491c3fdaab71caff9a139efe3823158ba614a448bfe4")
AUDIT = "4d258cf1aceef4750dd9715e579002ef8de1e2754e4b924acf03083da7eabc32"
SCENES = ("quiet", "desk", "mixed", "rush")
METHODS = ("raw", "raw_batch", "rule_first", "focus")
COMMON = ("weights", "wheel", "format", "python", "service", "quantization",
          "settings", "warm_request", "tasks")


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def checked(file, digest):
    raw = file.read_bytes()
    need(sha256(raw).hexdigest() == digest, "digest")
    return raw


def compare(runs):
    """Compare evidence, not filenames. Missing facts must never count as equal."""
    bad, missing = set(), set()
    if len(runs) != 2:
        return {"status": "unknown", "conflicts": [], "missing": ["two_slot_profiles"]}
    for key in COMMON:
        values = [r.get(key) for r in runs]
        if any(v is None or v == "" for v in values):
            missing.add(key)
        elif any(v != values[0] for v in values):
            bad.add(key)
    for slots, r in enumerate(runs, 1):
        for key, expected in (("host_weights", r.get("weights")), ("slots", slots),
                              ("host_slots", slots), ("warm_first", True), ("trials_checked", True)):
            if r.get(key) is None or expected is None:
                missing.add(key)
            elif type(r[key]) is not type(expected) or r[key] != expected:
                bad.add(key)
    return {"status": "conflict" if bad else "unknown" if missing else "matched",
            "conflicts": sorted(bad), "missing": sorted(missing)}


def session(bench, slots, audit):
    folder = bench / "evidence" / f"s{slots}"
    seal = json.loads(checked(folder / "seal.json", SEALS[slots - 1]))
    read = lambda name: checked(folder / name, seal[name])
    cfg = json.loads(read("lock.json"))
    log = list(map(json.loads, read("monitor.jsonl").splitlines()))
    trials = list(map(json.loads, read("trials.jsonl").splitlines()))
    need([r["phase"] for r in log] == ["start", "warmup"] + ["resident"] * 17 +
         ["complete", "closed"] and log[0]["lock"] == seal["lock.json"] and
         all(a["clock"] <= b["clock"] for a, b in zip(log, log[1:])), "monitor")
    warm, host = log[1], log[1]["host"]
    need(host["model"] == cfg["model"] and host["context"] == cfg["context"]
         and host["cloud"] is False and warm["reply"]["finish_reason"] == "stop", "warmup")
    audit["_bill"](warm["reply"]["usage"])
    need([t["spec"] for t in trials] == cfg["order"] and len(trials) == 16, "order")
    seen, tasks, calls = set(), {}, 1
    for j, t in enumerate(trials):
        spec, data = t["spec"], t["data"]
        scene, method = spec["scene"], spec["method"]
        need(scene in SCENES and method in METHODS and (scene, method) not in seen and
             spec["slots"] == slots and t["n"] == j and log[j+2]["after"] == calls, "coverage")
        seen.add((scene, method))
        key = f"examples/{scene}.jsonl"
        need(cfg["files"][key] == spec["sha256"], "input")
        stream = list(map(json.loads, checked(bench / key, spec["sha256"]).splitlines()))
        bill = audit["audit"](stream, spec, data)  # Checks starts, prefix, coverage, usage, peak.
        calls += bill["calls"]
        question = [e for e in stream if e["source"] == "chat"][-1]
        direct, = [a["job"] for a in data["attempts"] if a["job"]["kind"] == "chat"]
        need(direct["events"] == [dict(question, issued=question.get("issued", question["at"]))],
             "different personal task")
        task = (spec["sha256"], cfg["files"][f"examples/{scene}.goals.json"], direct["messages"])
        need(tasks.setdefault(scene, task) == task, "different task across methods")
    need(log[-3]["after"] == calls and all(r["attempts"] == calls for r in log[-2:]), "call count")
    need(all(r["valid"] is True and r["runner"] == [slots] and r["capacity_checked"] is True
             and r["stats"]["context_length"] == cfg["context"] for r in log[2:-2]), "runner")
    return dict(weights=cfg["weights"], host_weights=host["sha256"], slots=cfg["slots"],
                host_slots=host["slots"], service=host["version"], quantization=host["quantization"],
                format=cfg["format"], wheel=cfg["wheel"], python=cfg["python"], tasks=tasks,
                settings=[cfg[k] for k in ("model", "context", "temperature", "output_limit",
                                           "structured_events", "window_ms", "batch_limit")],
                warm_request=warm["job"], warm_first=log[2]["after"] == 1,
                trials_checked=True, calls=calls-1)


def synthetic():
    first = dict.fromkeys(COMMON, "example")
    first.update(slots=1, host_slots=1, host_weights="example", warm_first=True, trials_checked=True)
    second = dict(first, slots=2, host_slots=2)
    tests = [("same", {}, "matched"), ("wrong_weights", {"host_weights": "different"}, "conflict"),
             ("wrong_slots", {"host_slots": 1}, "conflict"), ("other_task", {"tasks": "different"}, "conflict"),
             ("no_warmup_evidence", {"warm_first": None}, "unknown")]
    results = {}
    for name, change, expected in tests:
        results[name] = compare([first, dict(second, **change)])["status"]
        need(results[name] == expected, "synthetic control")
    return results


def main(bench):
    validator = bench / "audit_trials.py"
    checked(validator, AUDIT)
    audit = runpy.run_path(str(validator))
    runs = [session(bench, s, audit) for s in (1, 2)]
    observed = compare(runs)
    return dict(recorded=observed, format=runs[0]["format"], service=runs[0]["service"],
                slots=[r["slots"] for r in runs], calls_excluding_warmup=[r["calls"] for r in runs],
                warmups_per_slot=1, checked_trials=32, distinct_schedules=4, synthetic=synthetic(),
                unknown=["per_request_loaded_weights", "hardware_parallelism", "effective_sampling_settings",
                         "live_installation", "independent_goal_correctness"])


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        print(json.dumps(synthetic(), indent=2))
        sys.exit(0)
    try:
        need(len(sys.argv) == 2 and not sys.argv[1].startswith(("//", "\\\\")), "local bench")
        report = main(Path(sys.argv[1]))
    except (OSError, KeyError, IndexError, TypeError):
        report = {"recorded": {"status": "unknown"}, "reason": "missing_or_unreadable_evidence"}
    except ValueError:
        report = {"recorded": {"status": "conflict"}, "reason": "inconsistent_or_changed_record"}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit({"matched": 0, "conflict": 1, "unknown": 2}[report["recorded"]["status"]])
