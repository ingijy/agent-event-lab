"""Offline review or import check(trials) after running probe.suite(factory)."""
import json
from pathlib import Path
import sys


def require(ok, why):
    if not ok:
        raise ValueError(why)


def check(trials, *, baseline=False):
    """With baseline=False, require no redundant delivery before the exact read."""
    names = {"early","due","prior","held","preview","lost","renamed","seven","eight"}
    require(set(trials)==names,"测试场景不齐")
    duplicates = []
    for name, case in trials.items():
        rows, events = case["rows"], case["events"]
        old = events[0]["value"]
        require(case["report"]["received"]==len(events) and not case["report"]["calls"],name+" 采集不完整")
        require(len(rows)==case["report"]["visible"],name+" 收件数不符")
        # Optional later invalidation notices are a separate feature.
        for change in (r for r in rows if r["label"]=="更正"):
            require(change["kind"]=="push" and change["admitted"]==len(events)
                    and old not in change["text"] and events[-1]["value"] not in change["text"],
                    name+" 非后续独立更正")
        writes = [r for r in rows if r["label"]!="更正"]
        questions = [r for r in writes if r["kind"]=="chat"]
        replies = [r for r in writes if r["kind"]=="answer"]
        alerts = [r for r in writes if r["kind"]=="push"]
        require(len(questions)==len(replies)==1 and len(writes)==len(alerts)+2,name+" 提问答复或额外内容不符")
        q, a = questions[0], replies[0]
        require(q["admitted"]==2 and q["text"]=="对话 · "+events[1]["value"]
                and a["label"]=="答复" and writes.index(q)<writes.index(a),name+" 回显或答复来源异常")
        if name in ("lost","renamed"):
            require("未找到" in a["text"] and old not in a["text"] and a["admitted"]==3,name+" 仍按旧件答")
            require(len(alerts)==int(name=="renamed"),name+" 失效或新件提醒异常")
            if alerts:
                require(events[-1]["value"] in alerts[0]["text"] and old not in alerts[0]["text"],"新件被吞或错发原件")
            continue
        if name=="preview":
            require("第 1/1 页" in a["text"] and len(alerts)==1 and old in alerts[0]["text"],
                    "列表未明确读取原文，仍应提醒")
            continue
        require("原文「"+old+"」" in a["text"],name+" 缺原件答复")
        if name=="prior":
            require(len(alerts)==1 and alerts[0]["admitted"]==1 and old in alerts[0]["text"]
                    and writes.index(alerts[0])<writes.index(q),"已经实际写出的提醒不能抹除")
        elif alerts:
            require(len(alerts)==1 and old in alerts[0]["text"] and alerts[0]["admitted"]>=2,
                    name+" 无关或重复多次提醒")
            if baseline:
                require(writes==[q,alerts[0],a] and alerts[0]["observed"]==a["observed"],name+" 非原记录复现")
            duplicates.append(name)
    target = {"due","held","seven"} if baseline else set()
    require(set(duplicates)==target, "同一原件重复提醒 "+str(duplicates))
    return sorted(duplicates)


if __name__ == "__main__":
    batch = json.loads(Path(sys.argv[1]).read_bytes())
    baseline = sys.argv[2:]==["--dev10"]
    require(not baseline or batch["version"]=="0.4.0.dev10","不能给其他版套用已知失败")
    print("已核对，重复提醒场景",check(batch["trials"],baseline=baseline))
