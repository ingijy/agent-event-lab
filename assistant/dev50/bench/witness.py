"""一次工程试用的补充收件核对。纯标准库，只接收解析后的事件、data 和终端原字节。

成功返回整数观察值，缺证或矛盾抛 ValueError。独立核三问中最后一问的直接调用、
可见答复与结束时间，核普通群聊短原文的预览、暂停清窗和重投。无需知道场次、方法、
业务词或答案。依赖公开的终端格式及全局开关回执。其他控制语法、需要截断的长引文、
重叠到末题的未决问答应另核。零时间差表示记录同刻，不能证明严格先后。

未核前两答内容、所有提醒的正确性、独立计时窗口的应触发时刻、计费、日志身份或真人已读。
"""
import re


MS = 1_000_000
LABELS = {"question": "提问", "answer": "答复", "preview": "预览", "control": "偏好",
          "calendar": "日历", "failure": "失败", "invalid": "无效", "push": "提醒"}


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _tick(x):
    return type(x) is int and x >= 0


def _visible(text):
    return "".join(c if c.isprintable() else " " for c in text)


def _pause(command):
    """只识别有约定的控制通道。疑问、引文或相似业务文字不参与开关判定。"""
    value = command.strip().rstrip("。！!")
    if value == "先别给我发任何提醒了":
        return True
    standard = re.fullmatch(r"(?:先)?(暂停|恢复)(?:所有|全部)提醒", value)
    _require(standard, "无法独立核实该控制语法")
    return standard[1] == "暂停"


def _direct(events, data, index):
    attempts = data["attempts"]
    _require(all(a["job"]["kind"] in ("event", "chat") for a in attempts), "未知调用类别")
    chats = [a for a in attempts if a["job"]["kind"] == "chat"]
    _require(len(chats) == 1, "缺少或重复的直接聊天调用")
    call = chats[0]
    job, reply, event = call["job"], call["reply"], events[index]
    original = dict(event, issued=event.get("issued", event["at"]))
    _require(job["events"] == [original] and job["ready"] == event["at"] and job["schema"] is None,
             "末题与开放请求的原件或版本不匹配")
    messages = job["messages"]
    _require([m["role"] for m in messages] == ["system", "user"]
             and messages[1]["content"] == event["value"], "末题的用户文字不匹配")
    start, end = call["start_ns"], call["end_ns"]
    _require(_tick(start) and _tick(end) and data["accepted_ns"][index] <= start < end <= data["elapsed_ns"],
             "直接调用的入站或完成时序不符")
    _require(reply["finish_reason"] == "stop" and isinstance(reply["text"], str)
             and reply["text"].strip(), "直接调用没有完整返回")
    return start, end, _visible(reply["text"])


class _Groups:
    def __init__(self):
        self.paused = False
        self.seen = {}
        self.current = {}
        self.pending = {}
        self.previews = self.quoted = self.omitted = 0
        self.cancelled = self.cancelled_items = self.muted = self.replays = 0

    def arrive(self, event):
        if event["source"] == "control":
            self.paused = _pause(event["value"])
            if self.paused and self.pending:
                self.cancelled += 1
                self.cancelled_items += len(self.pending)
                self.pending.clear()
            return
        if event["source"] != "group":
            return
        key, seq, value = event["key"], event["seq"], event["value"]
        version = (key, seq)
        identity = (event.get("issued", event["at"]), value)
        if version in self.seen:
            _require(self.seen[version] == identity, "同版群消息的发布时间或原文冲突")
            self.replays += 1
            return
        self.seen[version] = identity
        if seq < self.current.get(key, 0):
            self.replays += 1
            return
        self.current[key] = seq
        # 只承认本窗口仍有效的最新版本，更新后按新到达位置排序。
        self.pending.pop(key, None)
        if self.paused:
            self.muted += 1
        else:
            self.pending[key] = value

    def display(self, text):
        _require(not self.paused and self.pending, "静音或空窗口产生群聊预览")
        total = len(self.pending)
        sample = list(self.pending.values())[-8:]
        count = len(sample)
        expected = (f"群聊本窗口共 {total} 项，展示最近 {count} 项，另有 {total-count} 项未展示。"
                    "以下为原文节选，未判断重要性。" + "；".join(f"「{s}」" for s in sample))
        _require(text == _visible(expected), "预览与已入站的本窗口群聊原文、顺序或数量不符")
        self.previews += 1
        self.quoted += count
        self.omitted += total - count
        self.pending.clear()


def _check(events, data, screen):
    accepted = data["accepted_ns"]
    elapsed = data["elapsed_ns"]
    _require(isinstance(screen, bytes) and _tick(elapsed) and len(events) == len(accepted),
             "终端字节或入站记录缺失")
    for i, (event, tick) in enumerate(zip(events, accepted)):
        _require(_tick(tick) and tick <= elapsed and _tick(event["at"])
                 and _tick(event.get("issued", event["at"])) and event.get("issued", event["at"]) <= event["at"]
                 and _tick(event["seq"]) and event["seq"] > 0
                 and isinstance(event["key"], str) and event["key"]
                 and isinstance(event["value"], str) and event["value"].strip()
                 and (not i or (accepted[i-1] <= tick and events[i-1]["at"] <= event["at"])),
                 f"入站记录无效 {i}")
    questions = [i for i, e in enumerate(events) if e["source"] == "chat"]
    _require(len(questions) == 3, "仅支持三次提问的工程试用")
    direct = questions[-1]
    start, end, reply = _direct(events, data, direct)
    # 同一可见纳秒以前缀决定哪些事件已经入站。提问、控制都应在入站时立即回显。
    echoes = [(i, e["source"]) for i, e in enumerate(events) if e["source"] in ("control", "chat")]
    rendered, actual = [], []
    groups = _Groups()
    cursor = prior = pending = ties = 0
    open_waiting = False
    gap = None
    for n, line in enumerate(data["terminal"]):
        p, done, at = line["prefix"], line["done_ns"], line["at_ms"]
        kind, text = line["kind"], line["text"]
        _require(kind in LABELS and isinstance(text, str) and text.isprintable()
                 and kind not in ("failure", "invalid"), f"终端内容异常 {n}")
        _require(_tick(p) and cursor <= p <= len(events)
                 and _tick(at) and _tick(done) and prior <= done <= elapsed and at * MS <= done
                 and type(line["done_ms"]) in (int, float) and line["done_ms"] == done / MS
                 and (not p or accepted[p-1] <= done) and (p == len(events) or done <= accepted[p]),
                 f"写完时间与已入站前缀矛盾 {n}")
        if (p and done == accepted[p-1]) or (p < len(events) and done == accepted[p]):
            ties += 1
        for event in events[cursor:p]:
            if event["source"] in ("chat", "control"):
                _require(kind in ("question", "control"), f"本人输入未先回显 {n}")
            groups.arrive(event)
        cursor, prior = p, done
        rendered.append(f"{at:6} ms  {LABELS[kind]}  {text}\n")
        if kind in ("question", "control"):
            source, prefix = ("chat", "对话 · ") if kind == "question" else ("control", "规则已生效 · ")
            _require(p and events[p-1]["source"] == source and text == prefix + _visible(events[p-1]["value"]),
                     f"提问或控制回执错位 {n}")
            actual.append((p-1, source))
            if kind == "question":
                if p - 1 == direct:
                    _require(not pending and done <= start, "末题与未决问题重叠或记录晚于调用")
                    open_waiting = True
                pending += 1
        elif kind == "answer":
            _require(pending > 0, f"无对应提问的答复 {n}")
            if open_waiting:
                _require(done >= end, "直接答复早于对应调用结束")
                _require(text == reply, "直接答复不等于对应返回的可见文字")
                gap = done - end
                open_waiting = False
            pending -= 1
        elif kind in ("push", "preview"):
            _require(not groups.paused, f"暂停期间展示了提醒或预览 {n}")
            if kind == "preview":
                groups.display(text)
    for event in events[cursor:]:
        groups.arrive(event)
    _require(actual == echoes and pending == 0 and gap is not None, "控制或问答回执缺失、重复或乱序")
    _require(not groups.pending, "仍有未取消且未展示的群聊窗口")
    _require("".join(rendered).encode("utf-8") == screen, "终端原字节与结构记录不符")
    return dict(direct=1, gap_ns=gap, previews=groups.previews, quoted=groups.quoted,
                omitted=groups.omitted, cancelled=groups.cancelled, cancelled_items=groups.cancelled_items,
                muted=groups.muted, replays=groups.replays, tied_writes=ties)


def check_trial(events, data, screen_bytes):
    """返回直接答复时间差和群聊观察计数。cancelled 为取消的窗口数，单条计入 cancelled_items。"""
    try:
        return _check(events, data, screen_bytes)
    except (TypeError, KeyError, AttributeError, IndexError, OverflowError) as exc:
        raise ValueError(f"记录缺失或格式不符 {exc}") from exc
