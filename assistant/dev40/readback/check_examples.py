"""Exercise two contrasting pairs on the installed product, using only local examples."""
import json
from pathlib import Path
from runpy import run_path

from eventlab.domain import Event
from eventlab.replay import verify

DIR = Path(__file__).resolve().parent


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def inspect(row, once):
    case = row["id"]
    photo = case in ("a1", "a2")
    expected = {"a1": "闪光灯交到青台。", "a2": "闪光灯交到蓝台。", "b1": "检票册改送到中区。", "b2": None}[case]
    if not once:
        expected = None
    answers = [n for n in row["notes"] if n["kind"] == "answer"]
    pushes = [n for n in row["notes"] if n["kind"] == "push"]
    visible = "\n".join(n["text"] for n in row["notes"])
    check(row["replay"] and not row["fallback"] and len(answers) == (4 if photo else 3), case)
    check(not any(t in visible for t in ("红台", "北区", "白伞", "北门")), "无关或失效的正文")
    originals = [n for n in answers if n.get("mail_status") == "current"]
    if expected:
        check(originals == answers[:1] and expected in answers[0]["text"]
              and visible.count(expected) == 1, "单查原件")
    else:
        check(not originals and "未读取正文" in answers[0]["text"]
              and not any(t in visible for t in ("青台", "蓝台", "中区")), "拒绝时的正文")
    reads = [r[1:] for r in row["checks"] if r[-2] == "read"]
    request = ["crew", "72", 1, "read", True] if photo else ["team", "23", 5, "read", case == "b1"]
    check(reads == ([request] if once else []), "来源、版本、权限或次数")
    check("未读取正文" in answers[1]["text"] and not answers[1].get("reference"), "普通追问")
    check(len(pushes) == 1 and pushes[0]["mail_status"] == "current", "主动提醒")
    if photo:
        check("2015" in answers[2]["text"] and "暂停" in answers[2]["text"]
              and "只提醒直接提到我" in answers[-1]["text"]
              and "柔光箱" in pushes[0]["text"] and 2400 <= pushes[0]["at"] <= 2850, "到期范围")
    else:
        check("所有提醒类别已开启" in answers[-1]["text"] and "红旗" in pushes[0]["text"]
              and 1980 <= pushes[0]["at"] <= 2400, "主动恢复")
    return expected or "拒读"


def main():
    source = (DIR / "sample.jsonl").read_bytes()
    run = run_path(str(DIR / "observe.py"))["run"]
    for method in ("rule_first", "focus"):
        for once in (False, True):
            actual, records, errors = run(source, "bound", method, once)
            check(not errors and actual["complete"] == actual["total"] == 4, errors)
            receipts = []
            for row, data in zip(actual["rows"], records, strict=True):
                receipts.append(inspect(row, once))
                events = [Event(**e) for e in data["events"]]
                check(verify(events, data["record"]) == row["summary"], "回放摘要")
            check(receipts == (["闪光灯交到青台。", "闪光灯交到蓝台。", "检票册改送到中区。", "拒读"]
                               if once else ["拒读"] * 4), "输入顺序或版本")
            print(method, "开启单查" if once else "默认关闭", " / ".join(receipts))
    print("同一批四场的两种策略与单查开关均已核对。合成时钟，零模型调用。")


if __name__ == "__main__":
    main()
