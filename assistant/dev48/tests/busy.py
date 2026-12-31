"""Run with the installed Python. Two blocking local callbacks at most, no provider."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
import json
from pathlib import Path
import re
from threading import Condition, Event

from eventlab.ingress import LiveInbox
from eventlab.session import Session, Source
from eventlab.model import Reply

RESERVE = "@我 紫檀格留样 F30。"
ORIGINAL = "@我 珊瑚夹交周祺 K52。"
LOST = "@路诚 改用竹筒 H81。"
DISPUTE = "@我 水晶盒交万林 N24。"
WITNESS = "@我 手编袋已收 C96。"
QUESTIONS = ("请为陶坊拟一个短标题。", "用一句话描写池边的风。")
FIXED = "本地固定答复。"
RN = re.compile(r"(?<![A-Za-z0-9])R[1-9][0-9]*(?![A-Za-z0-9])")
MARKS = ("路诚", "紫檀格", "珊瑚夹", "周祺", "竹筒", "水晶盒",
         "万林", "手编袋", "F30", "K52", "H81", "N24", "C96")


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def trial(slots, mode, baseline, record):
    """Log receiver confirmations, never infer a successful interruption from elapsed time."""
    box, gate, release = LiveInbox(), Condition(), Event()
    feed = Source(box, "inbox")
    writes, calls = [], []
    record.update(slots=slots, mode=mode, writes=writes, requests=calls)
    busy = 0

    def receive(note):
        with gate:
            writes.append(dict(kind=note.kind, label=note.label, text=note.text, at=note.at,
                               admitted=note.admitted, busy=busy, released=release.is_set()))
            gate.notify_all()
        return True

    def blocked(job):
        nonlocal busy
        messages = job.messages()
        with gate:
            busy += 1
            calls.append(dict(kind=job.kind, messages=messages, entered_after=len(writes)))
            gate.notify_all()
        try:
            check(release.wait(20), "固定函数等待收尾超时")
            return Reply(FIXED, finish_reason="stop")
        finally:
            with gate:
                busy -= 1
                gate.notify_all()

    def signal(_):
        with gate:
            gate.notify_all()

    def wait_for(predicate, name):
        with gate:
            if not gate.wait_for(lambda: predicate() or task.done(), timeout=6):
                raise TimeoutError("未等到 " + name)
            if not predicate():
                task.result()
                raise ValueError("提前结束，缺 " + name)

    def receipt(label, part):
        def matches():
            return [r for r in writes if r["label"] == label and part in r["text"]]
        wait_for(matches, label+" "+part)
        return matches()[0]

    args = dict(slots=slots, receiver=receive, window=400)
    try:
        client = Session(box, track_mail=True, **args)
    except TypeError as e:
        if not baseline or "track_mail" not in str(e):
            raise
        record["unsupported"] = str(e)
        client = Session(box, **args)
    else:
        check(not baseline, "已支持 track_mail，不得按旧版放宽要求")

    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(client.run, model=blocked, max_calls=slots)
        task.add_done_callback(signal)
        try:
            # A second number makes an accidental constant R1 visibly wrong.
            feed.post("reserve", 1, RESERVE, issued=0)
            reserve = receipt("提醒", RESERVE)
            feed.post("target", 1, ORIGINAL, issued=0)
            if mode == "answer-conflict":
                box.post("chat","reader",1,"查来信 珊瑚夹")
                seen = receipt("答复", ORIGINAL)
                check("原文" in seen["text"], "只收到预览")
            else:
                seen = receipt("提醒", ORIGINAL)
            numbers = RN.findall(seen["text"])
            check(baseline or len(numbers) == 1 and numbers != RN.findall(reserve["text"]),
                  "目标写出没有独立唯一 R 号")
            record["displayed"] = numbers[0] if numbers else None
            for i in range(slots):
                box.post("chat","questions",i+1,QUESTIONS[i])
            wait_for(lambda: busy == slots, "全部固定回调进入")
            if mode == "answer-conflict":
                feed.post("target",1,DISPUTE,issued=0)
            else:
                feed.post("target",2,LOST,issued=0)
            feed.post("proof",1,WITNESS,issued=0)
            proof = receipt("提醒", WITNESS)
            if not baseline:
                correction = receipt("更正","")
            box.post("control","preferences",1,"暂停所有提醒")
            pause = receipt("偏好","规则已生效 · 暂停所有提醒")
            box.post("chat","reader",2,"现在的提醒设置是什么？")
            status = receipt("答复","已暂停所有提醒。")
            with gate:
                check(busy == slots and not release.is_set(), "回调过早结束")
                record["released_after"] = len(writes)
        finally:
            release.set()
            box.close()
        record["summary"] = task.result(timeout=6)

    summary = record["summary"]
    check(len(calls) == summary["calls"] == slots, "回调数量异常")
    prompts = []
    for call in calls:
        msg = call["messages"]
        check(call["kind"] == "chat" and [m["role"] for m in msg] == ["system","user"],
              "调用来源或消息结构异常")
        check(not any(s in json.dumps(msg,ensure_ascii=False) for s in MARKS), "请求附带信件内容")
        prompts.append(msg[-1]["content"])
    check(sorted(prompts) == sorted(QUESTIONS[:slots]), "回调不是指定的独立问题")
    check(sum(w["label"]=="只读答复" and w["text"]==FIXED and w["released"] for w in writes) == slots,
          "释放后固定回执不完整")
    check(pause["text"]=="规则已生效 · 暂停所有提醒" and status["text"]=="已暂停所有提醒。",
          "暂停或状态答复不准确")
    check((proof["kind"],pause["kind"],status["kind"]) == ("push","control","answer"),
          "回执类型不符")
    change_at = 3 + slots + int(mode=="answer-conflict")
    check((proof["admitted"],pause["admitted"],status["admitted"],summary["received"]) ==
          (change_at+1,change_at+2,change_at+3,change_at+3), "投递或确认步骤错位")
    check(summary["conflicts"] == int(mode=="answer-conflict"), "失效原因未进入指定分支")
    changes = [w for w in writes if w["label"]=="更正"]
    check(len(changes)==int(not baseline), "更正多发或漏发")
    for w in [proof,pause,status,*changes]:
        check(w["busy"]==slots and not w["released"], "固定回调未占满时才收到")
    check(all("N24" not in w["text"] and "H81" not in w["text"] for w in writes), "失效正文被输出")
    if not baseline:
        check(correction["kind"]=="push" and correction["admitted"] in (change_at,change_at+1)
              and RN.findall(correction["text"]) == numbers,
              "不是独立推送，或更正编号错绑")
        check(not any(s in correction["text"] for s in MARKS), "更正带出了正文")
        check(writes.index(seen)<writes.index(correction)<writes.index(pause)<writes.index(status),
              "更正、暂停和设置顺序不符")
    record["passed"] = None if baseline else True


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--dev10", action="store_true",help="old API control only, no feature score")
    args = p.parse_args()
    v = version("agent-event-lab")
    check(not args.output.exists() and not str(args.output).replace("\\","/").startswith("//"), "请给出本机新文件")
    check(not args.dev10 or v=="0.4.0.dev10", "仅原 dev10 可用基线模式")
    report = dict(version=v, baseline=args.dev10, trials=[])
    try:
        for slots in (1,2):
            for mode in ("push-removed","answer-conflict"):
                r = {}
                report["trials"].append(r)
                trial(slots, mode, args.dev10, r)
                print(slots, mode, "仅旧接口校准" if args.dev10 else "满槽更正已收",
                      "编号", r["displayed"], "调用", len(r["requests"]))
    except Exception as e:
        report["error"] = f"{type(e).__name__}: {e}"
        raise
    finally:
        with args.output.open("x",encoding="utf8") as f:
            json.dump(report,f,ensure_ascii=False,indent=2)
