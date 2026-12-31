"""按接收器记录离线复算。--show 可看同一个人前后两版的实际来回。"""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import argparse
import json
import runpy


HERE = Path(__file__).resolve().parent


def load(name):
    return json.loads((HERE/name).read_bytes())


def checked():
    if not __debug__:
        raise RuntimeError("请勿带 -O 禁用检查")
    for path, digest in load("inputs.json").items():
        target = HERE/path
        if (not target.is_file() or target.resolve() != target or
                not target.is_relative_to(HERE) or sha256(target.read_bytes()).hexdigest() != digest):
            raise ValueError(f"文件与采集绑定不一致 {path}")
    return {n:runpy.run_path(str(HERE/(n + ".py"))) for n in ("weave", "reading", "reassign", "resume")}


def summarize(scripts):
    report = {}
    for tag in ("dev39", "dev40"):
        raw = load("raw/"+tag+"-weave.json")
        score = scripts["weave"]["audit"](raw)
        assert all(c["ok"] for c in score["checks"] if c["label"] in ("contract", "replay"))
        disclosure = [c for c in score["checks"] if c["label"].startswith("disclosure ")]
        groups = [c["group"] for c in disclosure]
        assert len(groups) == len(set(groups)) == len(raw["streams"]) == 4
        failures = Counter(x["label"].split("/")[-1].split(" [")[0] for x in score["failures"])
        reading = scripts["reading"]["audit"](load("raw/"+tag+"-reading.json"))
        handover = scripts["reassign"]["audit"](load("raw/"+tag+"-reassign.json"))
        recover = {}
        for case in ("resume", "repause", "urgent_idle", "urgent"):
            got = scripts["resume"]["audit"](load("raw/"+tag+"-"+case+".json"))
            recover[case] = {key:got[key] for key in (
                "passed", "issues", "expected", "covered", "missing", "false_ids", "duplicate",
                "new_after_accept", "inflight", "overlap", "urgent", "calls")}
        report[tag] = dict(weave=dict(
            groups=groups, disclosed=[c["group"] for c in disclosure if not c["ok"]],
            total=score["total"], passed=score["passed"], failed_by_goal=dict(failures),
            failures=score["failures"]),
            proofreading={k:reading[k] for k in ("total","turns","counts","problems","restricted_number_hits")},
            theatre={k:handover[k] for k in ("ok","total","passed","failures","resume_links","violations")},
            correction=recover)
    return report


def conversation(source, person, route):
    lane, = [x for x in source["streams"] if x["person"] == person and x["route"] == route]
    for entry in lane["log"]:
        if entry["op"] == "feed":
            print("\n",entry["phase"], json.dumps(entry["grants"],ensure_ascii=False))
        elif entry["op"] == "submit":
            print(entry["seq"],"本人",entry["text"])
        else:
            print("    ",entry["kind"],entry["origin"],entry["label"],entry["text"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--show", choices=("su","pei"))
    parser.add_argument("--route", choices=("notify","refresh"), default="notify")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    findings = summarize(checked())
    if args.json:
        print(json.dumps(findings,ensure_ascii=False,indent=2,sort_keys=True))
        return
    if findings != load("summary.json"):
        raise RuntimeError("复算结果不同，请用 --json 查看差异。")
    for tag, part in findings.items():
        a = part["weave"]
        print(tag, "越界路径", len(a["disclosed"]),"/",len(a["groups"]),
              "未通过项目", a["failed_by_goal"])
        print("  同组校勘", part["proofreading"]["counts"])
        print("  旧提醒更正", [(k,len(o["covered"]),o["expected"]) for k,o in part["correction"].items()])
        if args.show:
            conversation(load("raw/"+tag+"-weave.json"),args.show,args.route)
    print("已离线核对两版记录。四条路径共用一组输入，仍有未办成的事。")


if __name__ == "__main__":
    main()
