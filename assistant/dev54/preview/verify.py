"""Recheck comparable receipts. Old kits and local model calls are never silently replayed."""
from hashlib import sha256
import argparse
from importlib.metadata import version
import json
from pathlib import Path
import runpy
import subprocess
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TAG = "0.4.0.dev54"
PIN = "9f881811459fbc813ec2a7527e35fd69fd5c8ddec45d0582dc61d999e771efb3"


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def read(p):
    return json.loads(p.read_bytes())


def normalize(obj):
    return json.loads(json.dumps(obj, allow_nan=False))


def again(name):
    command = [sys.executable, "-I", "-B", "-X", "utf8", str(HERE / name)]
    r = subprocess.run(command, capture_output=True, timeout=45)
    if r.returncode or r.stderr:
        raise ValueError(name, r.stderr.decode("utf8")[-480:])
    return [json.loads(line) for line in r.stdout.splitlines()]


def dialog(repeat):
    lib = runpy.run_path(str(HERE / "check_dialog.py"))
    source = HERE / "streams.json"
    rows = read(source)
    assert len(rows) == 8
    for tag, host in (("dev52r1", "plain"), ("dev54", "plain"), ("dev54", "catalogue")):
        if host=="catalogue":
            lib = runpy.run_path(str(HERE / "check_work.py"))
        report = read(HERE / "results" / (tag + "-" + host + ".json"))
        assert report["sha256"] == digest(source) and report["host"] == host
        assert report["version"] == ("0.4.0.dev52" if tag == "dev52r1" else TAG)
        assert report["results"] == lib["summary"](report["rows"]) and len(report["rows"]) == 64
        if repeat and tag == "dev54":
            fresh = normalize(lib["measure"](source, host))
            assert report == fresh, ("收件、入口或评分发生变化", host)
        paired = set()
        for x in report["rows"]:
            i, kind, route = x["case"], x["action"], x["route"]
            triple = (i, kind, route)
            assert triple not in paired and 1 <= i <= len(rows)
            paired.add(triple)
            assert x["initial"] == lib["score"](rows[i - 1], kind, x["direct"])
            assert x["final"] == lib["score"](rows[i - 1], kind, x["follow"] or x["direct"])
            assert bool(x["follow"]) == bool(x["extra"])
            for run in (x["direct"], x["follow"]):
                if not run:
                    continue
                assert run["route"] == route and (route == "integrated" or run["replay"] is True)
                assert not run["calls"]
        table = report["results"]
        assert table["same"] and table["by_route"]["manual"] == table["by_route"]["integrated"]
        for op, item in table["by_route"]["manual"].items():
            print(tag, host, op, f"前提 {item['ready']}/{item['total']}，原话 {item['done']}，"
                  f"允许加答后 {item['assisted']}，加答 {item['extra']}，提示 {item['prompts']}，"
                  f"改错 {item['wrong_change']}，直达 {item['urgent']}。")


def different_modes(repeat):
    # Keep the old, intentionally different public SDK configurations visible.
    path = HERE / "streams.json"
    lib = runpy.run_path(str(HERE / "check_dialog.py"))
    report = read(HERE / "results/dev54-different-modes.json")
    assert report["version"] == TAG and report["sha256"] == digest(path)
    assert report["host"] == "catalogue" and len(report["rows"]) == 64
    if repeat:
        assert normalize(lib["measure"](path, "catalogue")) == report
    rows = read(path)
    assert lib["summary"](report["rows"]) == report["results"]
    assert not report["results"]["same"]
    check = []
    for left, right in zip(report["rows"][::2], report["rows"][1::2]):
        assert left["route"] == "manual" and right["route"] == "integrated"
        assert (left["case"], left["action"]) == (right["case"], right["action"])
        for obs in (left, right):
            for key, origin in (("initial","direct"), ("final","follow")):
                raw = obs[origin] or obs["direct"]
                assert obs[key] == lib["score"](rows[obs["case"]-1],obs["action"],raw)
                assert not raw["calls"] and not obs[key]["leaked"] and not obs[key]["wrong_change"]
        if left["final"] != right["final"] or left["initial"] != right["initial"]:
            check.append((left["case"], left["action"], left["final"]["done"], right["final"]["done"]))
    assert check == [(n, "free", False, True) for n in range(1,9)]
    print("混用普通对话和事项输入的已知失败保留。未点功能名时加答后分别为 0/8 和 8/8。")


def controls(repeat):
    for key, name in (("action", "check_action.py"), ("authorization", "compare.py")):
        row = read(HERE / "results" / (key + ".json"))
        assert row["wheel"] == PIN and row["driver"] == digest(HERE / name)
        if repeat:
            assert again(name) == row["results"], key
    data = read(HERE / "results/authorization.json")["results"][0]
    assert data["version"] == TAG and not data["first_failure"]
    assert data["pairs"] == 31 and all(data["counts"][k] == 31 for k in
                 ("comparable", "exercised", "scalar_ok", "batch_ok", "equal"))
    print("31 对授权组合逐件核对。原号变更或暂时不可核实时，只提示再查，未替本人执行。")


def interactive(repeat, entry=False):
    code = runpy.run_path(str(HERE / "terminal.py"))
    doc = read(HERE / "results/terminal.json")
    assert doc["version"] == TAG and doc["code"] == 0
    assert doc["wheel"] == PIN and doc["script"] == digest(HERE / "terminal.py")
    assert doc["desk"] == digest(HERE / "desk.py")
    tab = code["score"](doc["tape"])
    assert all(doc[k] == v for k,v in tab.items())
    if repeat:
        run = code["exercise"](ROOT / "start.py" if entry else HERE / "desk.py", entry)
        assert run["pushes"] == doc["pushes"] and run["previews"] == doc["previews"]
    print("四批实收顺序为默认、星轨、临时改为月面、恢复默认。两次查状态均早于预览。")


def slow():
    data = read(HERE / "results/permissions.json")
    source = ROOT / "pressure/results/restore-dev54.json"
    assert data["wheel_sha256"] == PIN and data["version"] == TAG
    assert data["original"] == digest(source) and data["inputs"] == digest(HERE / "check_groups.py")
    lib = runpy.run_path(str(HERE / "check_groups.py"))
    base = [x for x in read(source)["runs"] if x["trace"]["mode"] == "permit"]
    distinct = set()
    for entry in base + data["runs"]:
        trace, stats = entry["trace"], entry["audit"]
        for row in trace["writes"]:
            if row["origin"]:
                row["origin"] = tuple(row["origin"])
        summary = normalize(lib["audit"](trace))
        assert all(stats[k] == value for k, value in summary.items())
        assert stats["complete"] and not stats["problems"] and trace["summary"]["calls"] == 0
        assert trace["read_ms"] == 50 and trace["write_ms"] == 120 and trace["limit_ms"] == 750
        assert trace["batched"] and trace["mode"] == "permit" and trace["case"] == "expiry"
        batch = trace.get("grouped_permissions", False)
        resume = trace.get("group_resume", False)
        distinct.add((trace["slots"], batch, resume))
        groups = trace.get("permission_groups", [])
        assert bool(groups) == batch
        for request in groups:
            grants = request["grants"]
            assert 0 < len(grants) <= 8 and request["requests"] == [g[0] for g in grants]
            assert all(type(g[1]) is bool for g in grants)
        print(f"额度 {trace['slots']}，合并核权 {int(batch)}，分组恢复 {int(resume)}，"
              f"限时内更正 {len(stats['timely'])}/{len(stats['wanted'])}，急件 {int(stats['urgent_ok'])}/1。")
    assert len(distinct) == len(base) + len(data["runs"]) == 8


def streams():
    lib = runpy.run_path(str(HERE / "pending.py"))
    for n in (1,2):
        data = read(HERE / "results" / f"live-{n}.json")
        assert data["wheel"] == PIN and data["driver"] == digest(HERE / "pending.py")
        assert data["slots"] == n and data["model"] == "llama3.1:8b"
        assert set(data["scenarios"]) == {"before", "during", "forbidden"}
        for key, run in data["scenarios"].items():
            assert run["slots"] == n and run["scenario"] == key
            m = lib["score"](run)
            assert m == data["scores"][key] and not m["private"] and not m["model_saw_private"]
            print(n, key, "已送达", m["complete"], "请求", m["calls"], "Token", m["tokens"],
                  "流中完成预览", m["preview_during_stream"])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repeat", action="store_true", help="用本版重做无模型的确定性部分")
    p.add_argument("--entry", action="store_true", help="键盘从本版启动器进入，需要已安装")
    flags = p.parse_args()
    assert sys.flags.isolated and sys.dont_write_bytecode
    assert version("agent-event-lab") == TAG and digest(ROOT / f"agent_event_lab-{TAG}-py3-none-any.whl") == PIN
    if flags.entry and not flags.repeat:
        p.error("use --entry with --repeat")
    dialog(flags.repeat)
    different_modes(flags.repeat)
    controls(flags.repeat)
    slow()
    streams()
    interactive(flags.repeat, flags.entry)
    print("预览与权限复核完成。真实时延与模型用量来自本次安装的存档，不重跑模型。")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("do not use -O")
    main()
