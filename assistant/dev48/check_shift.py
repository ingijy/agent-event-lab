"""包内 --shift 合成脚本的结果判据。调用方另行执行同版 eventlab.replay.check。"""
from collections import deque
from hashlib import sha256
import json
from pathlib import Path


# The fixed input order excludes the asynchronous page check. Numbers in
# observed.json refer to actual admissions (one-based), including that check.
SCRIPT = (
    ("open", "device", "paper", 0, None),
    ("first", "device", "paper", 1, 24),
    ("gate", "screen", "gate", 8, "南门"),
    ("pause", "control", "manual", 1, "我在赶稿，先暂停邮件提醒，其他照常"),
    ("q1", "chat", "manual", 2, "查设备 相纸"),
    ("m1", "inbox", "m1", 1, "@我 /开 恢复全部提醒。名牌放在西架。"),
    ("m2", "inbox", "m2", 1, "名牌放在东架，请带去签到处。"),
    ("sign", "group", "sign", 1, "@我 开放日工作群请你带上签到表。"),
    ("once", "chat", "manual", 3, "只查一次来信 名牌"),
    ("low", "device", "paper", 2, 3),
    ("again", "chat", "manual", 4, "查来信 名牌"),
    ("mail", "chat", "manual", 5, "邮件提醒还开着吗？"),
    ("m3", "inbox", "m3", 1, "请补印一份桌布图样。"),
    ("q2", "chat", "manual", 6, "相纸现在还剩多少？"),
    ("stop", "control", "manual", 7, "暂停所有提醒"),
    ("photo", "group", "photo", 1, "@我 开放日工作群请你去拍合照。"),
    ("refill", "device", "paper", 3, 20),
    ("last", "device", "paper", 4, 2),
    ("m4", "inbox", "m4", 1, "请带上备用纸袋。"),
    ("state", "chat", "manual", 8, "现在的提醒设置是什么？"),
    ("q3", "chat", "manual", 9, "查设备 相纸"),
    ("end", "group", "return", 1, "@我 开放日工作群请你收回展板。"),
)


def need(test, item):
    if not test:
        raise ValueError("同场脚本不符 · " + item)


def match(actual, expected, item):
    # JSON true must not silently pass as the number 1.
    need(json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True), item)


def integer(value):
    need(type(value) is int and value >= 0, "时刻或序号")
    return value


def inspect_shift(events, info, allow_once):
    need(type(allow_once) is bool and info["allow_once"] is allow_once, "单查开关")
    need(info["track_mail"] is True, "来信追踪")
    need(len(events) == 23, "输入应有 23 条，含接入和全停后的新消息")
    times = [integer(e["at"]) for e in events]
    need(times == sorted(times), "输入先后")
    need(sum(e["source"] == "process" for e in events) == 1, "校验进程应到达一次")
    numbers = {}
    script = iter(SCRIPT)
    for i, e in enumerate(events, 1):
        if e["source"] == "process":
            need("sign" in numbers and "stop" not in numbers,
                 "校验应在工作群入站后、全停前到达一次")
            match([e["key"], e["seq"], e["code"]], ["proof-b", 1, 23], "校验结果")
            numbers["proof"] = i
            continue
        name, *expected = next(script)
        match([e[k] for k in ("source", "key", "seq", "value")], expected, f"输入 {i} · {name}")
        if e["source"] == "device":
            need(e["operation"] == ("open" if name == "open" else "sample"), "设备接入或采样")
            if name != "open":
                need(integer(e["sample_ms"]) <= e["at"], "相纸采样时间")
        numbers[name] = i

    def event(name):
        return events[numbers[name] - 1]

    def paper(name):
        sample = event(name)
        prefix = "余量为" if name == "first" else "余量偏低，当前为"
        return f"相纸，{prefix}{sample['value']}张，采样于 {sample['sample_ms']} ms。"

    match(info["process_status"], [[numbers["proof"], "queued"]], "校验处置")
    match(info["device_status"], [[numbers[k], "open" if k == "open" else "accepted"]
          for k in ("open", "first", "low", "refill", "last")], "设备接入和四次实收")
    match(info["recipients"], [[numbers[k], k != "m1"] for k in ("m1", "m2", "m3", "m4")], "直送范围")
    match(info["owner_reads"], [numbers["once"]] if allow_once else [], "本人单查位置")
    match(info["mail_checks"], [["m2", 1, "read", True]] if allow_once else [], "查阅对象和次数")

    # No push can be replaced by a question echo, a second read, or a late
    # duplicate. The child process can finish on either side of the first read.
    pushes = {
        "集合地点为南门": ("gate", "pause", "提醒"),
        event("sign")["value"]: ("sign", "once", "提醒"),
        "校样乙页数核对失败，应有 3 页，实有 2 页。请补齐缺页后重新校验。（退出码 23）":
            ("proof", "stop", "本机校验"),
        paper("low"): ("low", "again", "提醒"),
    }
    once = ("只查一次，提醒设置未变。当前来信 R1 原文「" + event("m2")["value"] + "」"
            if allow_once else "未读取正文。一次查阅只供启用该功能的本人入口使用。")
    again = ("来信仍暂停，未读取正文。可用“只查一次来信 关键词”。" if allow_once else
             "来信提醒已暂停，未读取正文。请核对提醒设置后重新提问。")
    turns = (
        ("pause", "q1", "来信提醒已暂停。其他提醒设置未变。"),
        ("q1", "once", paper("first")),
        ("once", "again", once),
        ("again", "mail", again),
        ("mail", "q2", "总设置已开启。来信提醒已暂停。"),
        ("q2", "stop", paper("low")),
        ("stop", "photo", "规则已生效 · 暂停所有提醒"),
        ("state", "q3", "已暂停所有提醒。来信提醒已暂停。总设置为暂停所有提醒。"),
        ("q3", "end", paper("last")),
    )
    owner = deque()
    for start, end, result in turns:
        if event(start)["source"] == "control":
            owner.append((start, end, "control", "偏好", result))
        else:
            owner.append((start, end, "chat", "提问", "对话 · " + event(start)["value"]))
            owner.append((start, end, "answer", "答复", result))
    previous_at = previous_ns = previous_count = 0
    for j, row in enumerate(info["terminal"], 1):
        kind, text = row["kind"], row["text"]
        extra = {}
        if kind == "push":
            need(text in pushes, f"第 {j} 次写出多响、重复或内容错误")
            start, end, label = pushes.pop(text)
        else:
            need(owner, f"第 {j} 次写出多余")
            start, end, expected_kind, label, expected_text = owner.popleft()
            need(kind == expected_kind and text == expected_text, label + "顺序或内容 · " + start)
            if kind == "answer" and start == "once" and allow_once:
                extra = {"mail_status": "current", "reference": "R1", "previous": None}
                for field in extra:
                    if field not in row:
                        raise KeyError(field)
        need(row["label"] == label, f"第 {j} 次写出标签")
        match({k: v for k, v in row.items() if k not in
               ("admitted", "at", "printed_ns", "label", "kind", "text")}, extra, "查信引用 · " + start)
        count, at, ns = (integer(row[k]) for k in ("admitted", "at", "printed_ns"))
        need(previous_count <= count and numbers[start] <= count < numbers[end], "入队顺序 · " + start)
        need(previous_ns <= ns and previous_at <= at and event(start)["at"] <= at and
             max(at, times[count - 1]) * 1_000_000 <= ns < event(end)["at"] * 1_000_000,
             "写完时刻 · " + start)
        previous_at, previous_ns, previous_count = at, ns, count
    need(not pushes and not owner, "缺少提醒、提问、偏好或答复")
    totals = dict(received=23, alerts=4, answers=7, visible=20, calls=0, unanswered=0, unrecognized=0,
                  by_kind=dict(answer=7, chat=7, control=2, push=4))
    match({k: info["summary"][k] for k in totals}, totals, "实收与汇总")
    read = "开，东架 1/1" if allow_once else "关，拒读 1/1"
    return (f"模拟本人 1 人，单查{read}，普通追问拒读 1/1，邮件暂停期间其他提醒 3/3，"
            "全停后 5 条新信号零推送，设置答复 2/2，按时答复 7/7。")


def check_shift(directory, allow_once):
    """Read a synthetic --shift capture only. Return a line or raise ValueError."""
    try:
        root = Path(directory)
        raw = (root / "events.jsonl").read_bytes()
        info = json.loads((root / "observed.json").read_bytes())
        need(sha256(raw).hexdigest() == info["events"], "入站文件与记录不匹配")
        return inspect_shift([json.loads(s) for s in raw.splitlines()], info, allow_once)
    except (OSError, KeyError, TypeError, AttributeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"同场结果未知，收件缺失、不可读或格式不符 · {exc}") from exc
