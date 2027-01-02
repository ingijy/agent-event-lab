"""Replay original owner requests. The SDK receives only normal user actions and source events."""
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
import argparse
import json
import runpy
import sys

HERE = Path(__file__).resolve().parent
WHEEL = "9f881811459fbc813ec2a7527e35fd69fd5c8ddec45d0582dc61d999e771efb3"
VERSION = "0.4.0.dev54"


def read(p):
    return json.loads(p.read_bytes())


def measure(one, many, topics, registry, plans):
    # No expectations, slice ids or rubric inputs are passed into the SDK.
    raw = (registry / "cases.json").read_bytes()
    samples = (registry / "samples.json").read_bytes()
    assert one["input"] == sha256(samples).hexdigest()
    assert [c["text"] for c in json.loads(samples)["cases"]] == [r["request"] for r in one["rows"]]
    assert many["version"] == topics["version"] == VERSION and topics["opt_in"]
    report = runpy.run_path(str(HERE / "report_turns.py"))
    grade = runpy.run_path(str(HERE / "score_new.py"))["score"]
    return dict(control=dict(version=VERSION, single=report["single"](one),
                             multi=report["multi"](many, raw)), focus=grade(topics, plans.read_bytes()))


def main():
    parser = argparse.ArgumentParser(description="复算同版合成原件，或从头试用安装件。")
    parser.add_argument("--repeat", action="store_true", help="用当前安装件按同一权限和时序重演这三组")
    args = parser.parse_args()
    if not (__debug__ and sys.flags.isolated and sys.dont_write_bytecode):
        raise SystemExit("请使用 python -I -B -X utf8 replay_owner.py，保留断言")
    index = read(HERE / ("C12-D4-" + VERSION + ".json"))
    assert index["wheel"] == WHEEL
    assert sha256((HERE.parent / ("agent_event_lab-"+VERSION+"-py3-none-any.whl")).read_bytes()).hexdigest() == WHEEL
    source = {k: HERE / (k + "-" + VERSION + ".json") for k in ["C12-single", "C12-multi", "D4"]}
    assert {s.name:sha256(s.read_bytes()).hexdigest() for s in source.values()} == index["raw"]
    registry, plans = HERE / "C12", HERE / "D4/plans.json"
    args1 = [read(p) for p in source.values()]
    expected = measure(*args1, registry, plans)
    assert json.loads(json.dumps(expected)) == {k:index[k] for k in expected}
    if args.repeat:
        assert version("agent-event-lab") == VERSION
        runpy.run_path(str(HERE.parent / "验安装.py"))["verify_install"]()
        first = runpy.run_path(str(HERE / "controls.py"))["run"](registry / "samples.json")
        second = runpy.run_path(str(HERE / "follow.py"))["collect"](registry / "cases.json")
        third = runpy.run_path(str(HERE / "focus_turns.py"))["run"](plans, True)
        seen = json.loads(json.dumps([first, second, third]))
        assert measure(*seen,registry,plans) == expected, "新运行的效果有变化，保留原记录"
        assert seen == args1, "实收或执行路径变化，请按原文件逐项核对"
        print("重新提交的设置、听到的答复和实际收件均与原件相符。")
    c = expected["control"]
    s, m = c["single"], c["multi"]
    print(f"单句明确操作 {s['completed']}/{s['actions']}，误写 {s['wrong_write']}。原告警 {s['original_warnings']}/{s['expected_original']}。")
    print(f"多轮状态 {m['state']}/{m['steps']}，实收匹配 {m['receipts']}/{m['steps']}，原告警 {m['actual_base']}/{m['expected_base']}。")
    a = expected["focus"]
    for k in ("notify","refresh"):
        r = a[k]["summary"]
        print(f"{k} 关注三项同时通过 {r['ok']}/32，漏收 {r['miss']}/{r['wanted']}，多发 {r['extra']}，另确认 {r['yes']} 次。")
    assert a['equivalent']
    print("两种入口逐项相同，计一次。两处自由追问另核语义，见说明。")
    print("同版换题原件核对通过。")


if __name__ == "__main__":
    main()
