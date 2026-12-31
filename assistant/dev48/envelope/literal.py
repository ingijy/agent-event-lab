"""Narrow receipt audit of the PersonalInbox sample and its exact display format.

Emitted rows must account for every user-visible line. This deliberately does
not grade arbitrary assistant paraphrases. It cannot infer a hidden setting or
tell which internal copy supplied identical bodies. One input per 1000 ms step.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from literal_cases import check_note
finally:
    sys.path.pop(0)
from types import SimpleNamespace


def require(value, why):
    if not value:
        raise ValueError(why)


def unique(rows):
    result = {x["id"]: x for x in rows}
    require(rows and len(result) == len(rows), "会话缺失或重复")
    return result


def strict(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "字段重复")
    return obj


def decode(raw):
    return json.loads(raw, object_pairs_hook=strict)


def original(note, body, kind):
    require(isinstance(body, str) and body, "缺少预期正文")
    ref = note.get("reference")
    require(isinstance(ref, str) and re.fullmatch(r"R[1-9][0-9]*", ref), "缺少原件编号")
    check_note(SimpleNamespace(**note), body, kind=kind, reference=ref)


def one(index, step, goal, notes):
    arrivals = [item for item in step if not isinstance(item, dict)]
    require(len(arrivals) == 1, "这里只核对单输入步骤")
    item = arrivals[0]
    cmd = item if isinstance(item, str) else None
    reply, body, quiet = goal["reply"], goal["body"], goal["mute"]
    require(type(quiet) is bool and not (quiet and goal["push"]), "本步静音约定")
    expected = [["push", "提醒", text] for text in goal["push"]]
    if reply == "none":
        require(cmd is None, "缺少用户响应约定")
    elif reply == "control":
        require(cmd == ("/停" if quiet else "/开"), "开关约定")
        expected.append(["control", "偏好", None])
    else:
        require(cmd and reply in ("state","neutral","body"), "命令约定")
        expected.extend([["chat","提问",None], ["answer","答复",body]])
    require(len(notes) == len(expected), f"应写 {len(expected)} 行，实际 {len(notes)} 行")
    for note, (kind,label,content) in zip(notes,expected):
        require((note["kind"],note["label"]) == (kind,label), "收件角色错误")
        require(type(note["admitted"]) is int and note["admitted"] == index+1, "写出时已受理数量")
        text = note["text"]
        if kind == "push" or kind == "answer" and reply == "body":
            original(note, content, kind)
            if kind == "answer" and quiet:
                require(cmd.startswith("只查一次来信 "), "静音时只能明确单次授权")
            continue
        require("reference" not in note and "mail_status" not in note, "夹带原件标识")
        if kind == "chat":
            want = "现在的提醒设置是什么？" if cmd == "/查" else cmd
            require(text == "对话 · " + want, "回显错误")
        elif reply == "control":
            require(text == "规则已生效 · " + ("暂停所有提醒" if quiet else "恢复全部提醒"), "设置回执")
        elif reply == "state":
            require(cmd == "/查" and text == ("已暂停所有提醒。" if quiet else
                    "目前没有暂停，所有提醒类别已开启。"), "查询设置答复")
        else:
            neutral = {"未读取正文。无法核实唯一且可读的当前来信，请到原信箱核对。"}
            if quiet and not cmd.startswith("只查一次来信 "):
                neutral |= {"来信提醒已暂停，未读取正文。保留暂停只查一封，可输入“只查一次来信 关键词”。",
                            "当前设置不含来信提醒，未读取正文。你可以问“现在的提醒设置是什么？”"}
            require(text in neutral, "未识别的拒读答复或带额外内容")


def audit(inputs, goals, actual):
    source = unique([decode(line) for line in inputs.splitlines()])
    wanted = unique(decode(goals)["cases"])
    data = decode(actual)
    require(data["input_sha256"] == sha256(inputs).hexdigest(), "输入有变化")
    rows = unique(data["rows"])
    require(source.keys()==wanted.keys()==rows.keys(), "编号集合")
    counts, details, pairs = Counter(), [], {}
    for key, row in rows.items():
        case, goal = source[key]["steps"], wanted[key]["steps"]
        require(len(case)==len(goal)>0, "步数")
        grouped = [[] for _ in case]
        seen = Counter()
        last = -1
        for note in row["notes"]:
            t = note["at"]
            require(type(t) is int and 0 <= t < len(case)*1000 and last <= t, "跨步或时间次序")
            grouped[t//1000].append(note)
            seen[note["kind"]] += 1
            last = t
        stats = row["summary"]
        for name, number in [("received",len(case)), ("visible",len(row["notes"])),
                             ("alerts",seen["push"]), ("answers",seen["answer"]), ("calls",0)]:
            require(type(stats[name]) is int and stats[name]==number, "计数 " + name)
        ok = True
        for i,(step,g,notes) in enumerate(zip(case,goal,grouped)):
            counts["steps"] += 1
            tags = []
            if g["push"]:
                tags.append("push")
            if g["reply"]!="none":
                tags.append(g["reply"])
            if isinstance(step[-1], str) and step[-1].startswith("只查一次来信 "):
                tags.append("once_"+g["reply"])
            counts.update(tags)
            try:
                one(i,step,g,notes)
            except (ValueError, AssertionError) as exc:
                ok = False
                details.append([key,i+1,str(exc)])
            else:
                counts["matched"] += 1
                counts.update("ok_"+tag for tag in tags)
        pairs.setdefault(wanted[key]["pair"], []).append(ok)
        counts["cases"] += 1
        counts["ok_cases"] += int(ok)
    require(all(len(pair)==2 for pair in pairs.values()), "配对不完整")
    counts["pairs"] = len(pairs)
    counts["ok_pairs"] = sum(all(pair) for pair in pairs.values())
    return dict(counts=dict(counts), issues=details)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("inputs","goals","actual"):
        parser.add_argument(name,type=Path)
    args = parser.parse_args()
    result = audit(args.inputs.read_bytes(),args.goals.read_bytes(),args.actual.read_bytes())
    print(json.dumps(result,ensure_ascii=False))
    sys.exit(bool(result["issues"]))
