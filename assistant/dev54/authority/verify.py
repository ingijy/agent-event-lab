"""Recalculate from actual writes, including the known failed configurations."""
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import runpy
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
VERSION = "0.4.0.dev54"
WHEEL = "9f881811459fbc813ec2a7527e35fd69fd5c8ddec45d0582dc61d999e771efb3"


def read(name):
    return json.loads((HERE / name).read_bytes())


def digest(name):
    return sha256((HERE / name).read_bytes()).hexdigest()


def evidence(name, driver):
    doc = read("results/" + name + ".json")
    assert doc["wheel"] == WHEEL and doc["driver"] == digest(driver)
    return doc


def execute(file, *params):
    task = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(HERE / file), *params],
                          capture_output=True, encoding="utf8", timeout=38)
    assert task.returncode == 0 and not task.stderr, (file, task.stderr[-550:], task.stdout[-420:])
    return task.stdout


def statuses():
    cases, truth = read("cases.json"), read("truth.json")
    assert len(cases) == len(truth) == len({x["id"] for x in cases}) == 24
    lib = runpy.run_path(str(HERE / "check_status.py"))
    archived = evidence("first", "check_status.py")["rows"]
    # No labels in this subprocess. Input includes all failed admissions.
    actual = json.loads(execute("check_status.py", str(HERE / "cases.json")))
    assert archived == actual and len(archived) == 24 * 3 * 2
    results = lib["score"](actual, truth)
    assert results == read("results/status.json")
    for method, sent in (("cold", 0), ("preload", 12), ("linked", 12)):
        r = results[method]
        assert r["received"] == sent and r["needed"] == r["quiet"] == 12
        assert r["wrong"] == r["outside"] == r["extra"] == 0 and r["equivalent"] == 24
        assert len(r["errors"]) == 12 - sent
        print(method, "收到", sent, "/12，多发", r["extra"], "/12，宿主上报", r["reports"],
              "状态取值", r["calls"].get("status_read", 0), "有事件可回放", r["replayed"], "/24")


def commit():
    for mode, args, expected in (("standard", ["--legacy"], 6), ("guarded", [], 16)):
        rows = evidence(mode, "check_commit.py")["rows"]
        assert json.loads(execute("check_commit.py", *args)) == rows
        assert len(rows) == 16 and len({(r["case"], r["size"]) for r in rows}) == 16
        assert all(r["replay"] and r["guarded"] == (mode == "guarded") for r in rows)
        assert sum(r["joint"] for r in rows) == expected
        print(mode, "每项判断同时满足", expected, "/16")
    # Real threads have different clocks and may interleave. Only compare the contract.
    def score(text):
        records = [json.loads(s) for s in text.splitlines() if s.startswith("{")]
        assert len(records) == 4
        for raw in records[::2]:
            assert not raw["errors"] and raw["summary"]["calls"] == 0
            assert raw["written_ns"] == sorted(raw["written_ns"])
        before, after = records[1::2]
        assert before["wrong_stop"] == [before["original"]] and before["returned"] != before["original"]
        assert after["original"] == after["returned"] and not after["wrong_stop"]
        for group in (before, after):
            assert group["urgent"] == 1 and len(group["owner_answers"]) == 2
            assert not any(group[k] for k in ("stable_missing", "repeated_stops", "paused_pushes", "other_pushes"))
    score(evidence("concurrent", "desk.py")["rows"])
    score(execute("desk.py"))
    print("放映室两线程复现。旧接收方式把归还项报成停办，写出前复核保住原号。")


def dialogue():
    lib = runpy.run_path(str(HERE / "check_topics.py"))
    data = HERE / "subjects.json"
    rows = read("subjects.json")
    assert len(rows) == 12
    for tag in ("dev53", "dev54"):
        doc = read("results/" + tag + ".json")
        assert doc["version"] == "0.4.0." + tag and doc["sha256"] == digest("subjects.json")
        assert doc["host"] == "catalogue" and doc["results"] == lib["summary"](doc["rows"])
        if tag == "dev54":
            assert doc == json.loads(execute("check_topics.py", "--data", str(data), "--all"))
        seen = set()
        for row in doc["rows"]:
            case, act, route = row["case"], row["action"], row["route"]
            assert 1 <= case <= 12 and act in ("full","short","leave","both") and route in ("manual","integrated")
            seen.add((case, act, route))
            for field, run in (("initial", row["direct"]), ("final", row["follow"] or row["direct"])):
                assert row[field] == lib["score"](rows[case-1], act, run)
                assert not run["calls"] and (route == "integrated" or run["replay"] is True)
                assert not row[field]["leaked"] and not row[field]["wrong_change"] and row[field]["urgent"]
        assert len(doc["rows"]) == len(seen) == 96 and doc["results"]["same"]
        for name, t in doc["results"]["by_route"]["manual"].items():
            print(tag, name, "原话", t["done"], "/12，最多加答一句", t["assisted"],
                  "/12，实际加答", t["extra"], "建议", t["prompts"], "澄清", t["clarify"])


def keyboard():
    doc = evidence("keyboard", "keyboard.py")
    assert doc["desk"] == digest("../trial/desk.py")
    log = doc["output"]
    judged = {k: v for k, v in log.items() if k not in ("passed", "checks", "evidence_lines")}
    runpy.run_path(str(HERE / "keyboard.py"))["judge"](judged)
    assert judged == log and log["passed"]
    current = json.loads(execute("keyboard.py", str(ROOT / "trial/desk.py")))
    assert current["passed"] and current["checks"] == log["checks"]
    print("已从本人键盘确认优先位置，看到独立急件，撤销后恢复原有顺序。")


if __name__ == "__main__":
    if not __debug__ or not (sys.flags.isolated and sys.dont_write_bytecode):
        raise SystemExit("请用 python -I -B -X utf8 运行，不加 -O。")
    assert version("agent-event-lab") == VERSION
    assert digest("../agent_event_lab-" + VERSION + "-py3-none-any.whl") == WHEEL
    demonstration = execute("first.py")
    assert demonstration.count("二号机已校准") == 2 and demonstration.count("未发提醒") == 4
    statuses()
    commit()
    dialogue()
    keyboard()
    print("首查、写出和本人选择复核完成。")
