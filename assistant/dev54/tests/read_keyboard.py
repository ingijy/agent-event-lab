"""Read a keyboard.py recording offline. No demo, OCR, process or model is started."""
import argparse
from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import runpy
from types import SimpleNamespace


def driver():
    # Only the bundled test code is trusted. Never load code from the capture.
    return SimpleNamespace(**runpy.run_path(str(Path(__file__).resolve().with_name("keyboard.py"))))


def need(ok, why):
    if not ok:
        raise ValueError(why)


def exact(a, b):
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(b, sort_keys=True, allow_nan=False)


def unique(pairs):
    obj = dict(pairs)
    need(len(obj) == len(pairs), "JSON 字段重复")
    return obj


def check_lines(k, log):
    need(log["clock"] == "parent perf_counter_ns" and log["pipes_closed"] == ["stderr", "stdout"],
         "管道未收全或计时方式不同")
    need(log["mode"] in ("installed", "source") and type(log["windows_ocr"]) is bool, "运行方式")
    need(exact(log["exit_code"], 0) and log["errors"] == log["stderr"] == [], "演示未正常结束")
    rows = log["stdout"]
    need(rows and len(log["keyboard"]) == k.KEYS, "缺少输出或键盘行数不符")
    last_ns = last_ms = 0
    for i, row in enumerate(rows, 1):
        ns, text, eol = row["ns"], row["text"], row["eol"]
        need(type(ns) is int and ns >= last_ns, f"第 {i} 行接收时间倒退")
        need(eol in ("CRLF", "LF") and text and text.isprintable(), f"第 {i} 行格式")
        parsed = dict(ns=ns, eol=eol, text=text)
        if m := k.LINE.fullmatch(text):
            need(int(m[1]) >= last_ms, f"第 {i} 行演示时间倒退")
            last_ms = int(m[1])
            parsed.update(ms=last_ms, label=m[2], body=m[3])
        need(exact(row, parsed), f"第 {i} 行原文与解析不符")
        last_ns = ns
    flags = [r["text"] for r in rows if r["text"].startswith(("实际识别包内", "日历来自包内"))]
    need(flags == (["实际识别包内日历图片，不会读取你的屏幕。"] if log["windows_ocr"]
                   else ["日历来自包内图片的缓存识别结果。"]), "图像来源说明不符")


class Review:
    """Serve recorded rows to keyboard.exercise, preserving stdout order even on clock ties."""
    def __init__(self, log):
        self.rows = log["stdout"]
        self.typed = log["keyboard"]
        self.log, self.sent, self.used = {}, [], set()
        self.last = -1
        self.gate, self.eof = self, set()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def wait_for(self, predicate, timeout):
        # Check the interval in the trace. Never sleep during an offline read.
        gap = self.typed[len(self.sent)]["ns"] - self.sent[-1]["received_ns"]
        need(not predicate() and gap >= round(timeout * 1e9), "静音观察时段不足")

    def match(self, label, prefix, since, after):
        for i, row in enumerate(self.rows):
            if i <= after or row["ns"] < since or row.get("label") != label:
                continue
            if row.get("body", row["text"]).startswith(prefix):
                self.last = max(i, self.last)
                self.used.add(i)
                return i, row
        raise ValueError("缺少对应输出行 " + prefix)

    def wait(self, label, prefix, *, since=0, seconds=None):
        # Startup notices can arrive in different orders. A later preview must
        # follow the previously received answer by index as well as by time.
        return self.match(label, prefix, since, self.last if self.sent else -1)

    def send(self, text, label=None, prefix=None):
        n = len(self.sent)
        cmd = self.typed[n]
        start, flushed = cmd["ns"], cmd["flushed_ns"]
        need(type(start) is type(flushed) is int and
             self.rows[self.last]["ns"] <= start <= flushed, f"第 {n+1} 步发送顺序")
        # A reader thread may receive output before the writer timestamps flush.
        if self.sent:
            need(self.sent[-1]["flushed_ns"] <= start, "写入未完成就发送了下一条")
        rebuilt = dict(ns=start, text=text, eol="LF", bytes=len((text+"\n").encode()),
                       flushed_ns=flushed)
        row = None
        if prefix is not None:
            if label == "答复":
                echo = "对话 · " + ("现在的提醒设置是什么？" if text == "/查" else text)
                _, question = self.match("提问", echo, start, self.last)
                need(question["body"] == echo, "提问回显与输入不符")
            index, row = self.match(label, prefix, start, self.last)
            if text in ("/查", "/开") or text.startswith("回查来信 R") or prefix.startswith("规则已生效"):
                need(row["body"] == prefix, f"第 {n+1} 步回执多出内容")
            rebuilt.update(stdout_index=index, received_ns=row["ns"], delta_ns=row["ns"]-start)
        else:
            need(text == "退出" and start <= self.rows[-1]["ns"], "退出晚于结算")
        need(exact(cmd, rebuilt), f"第 {n+1} 步键盘内容、行号或时间不符")
        self.sent.append(rebuilt)
        return row


def audit(k, log):
    check_lines(k, log)
    io = Review(log)
    k.exercise(io)
    need(len(io.sent) == len(io.typed), "未复核全部键盘行")
    for key, value in io.log.items():
        need(exact(value, log[key]), "记录字段不符 " + key)
    # Source acknowledgements and pushes are printed by different threads.
    # Each receipt must follow its input, but can arrive before or after its push.
    pending = defaultdict(list)
    for cmd in io.sent:
        source = cmd["text"].partition(" ")[0]
        if source in ("公告", "来信", "群聊"):
            pending["已送入一条模拟" + source + "。是否提醒取决于当前设置和任务内容。"].append(cmd["ns"])
    for i, row in enumerate(io.rows[:-1]):
        text = row["text"]
        if text.startswith("已送入"):
            need(pending[text] and pending[text].pop(0) <= row["ns"], "模拟来件回执错位")
        elif row.get("label") == "日历":
            need(row["body"] == "截图解码完成，来源较早，保留较新的公告。", "旧图说明")
        elif "label" in row or row["ns"] > io.sent[0]["ns"]:
            need(i in io.used, f"第 {i+1} 行存在额外输出")
    need(not any(pending.values()), "模拟来件缺少回执")
    return dict(passed=True, mode=log["mode"], windows_ocr=log["windows_ocr"], **k.validate(log))


def verify(directory, *, rules=None):
    base = Path(directory)
    data = (base / "keyboard.json").read_bytes()
    log = json.loads(data.decode("utf8"), object_pairs_hook=unique)
    summary = json.loads((base / "summary.json").read_text(encoding="utf8"), object_pairs_hook=unique)
    key = sha256(data).hexdigest()
    need(key == summary["trace_sha256"], "键盘记录摘要不符")
    result = dict(**audit(rules or driver(), log), trace_sha256=key)
    need(exact(result, summary), "复算汇总与 summary.json 不一致")
    return log, result


def negative(k, log):
    # Swap two payloads only. Retain the chronological clocks and bypass the
    # file digest so the semantic checks must catch the misplaced correction.
    altered = deepcopy(log)
    rows = altered["stdout"]
    i = altered["keyboard"][1]["stdout_index"]
    j = next(n for n in range(i+1, len(rows)) if rows[n].get("label") == "提问")
    for key in ("label", "body"):
        rows[i][key], rows[j][key] = rows[j][key], rows[i][key]
    for row in (rows[i], rows[j]):
        row["text"] = f"{row['ms']:6} ms  {row['label']}  {row['body']}"
    check_lines(k, altered)
    try:
        audit(k, altered)
    except ValueError as exc:
        return str(exc)
    raise ValueError("未识别被调换的更正和追问")


def negative_lookup(k, log):
    # Retain the input, timing and target row. Simulate a stale answer after two choices.
    altered = deepcopy(log)
    rows = altered["stdout"]
    questions = [cmd for cmd in altered["keyboard"] if cmd["text"] == "更新的原文是什么"]
    need(len(questions) == 2, "缺少选择前后两次追问")
    old = next(c for c in altered["keyboard"] if c["text"] == "刚才那封有更新吗")
    row = rows[questions[0]["stdout_index"]]
    row["body"] = rows[old["stdout_index"]]["body"]
    row["text"] = f"{row['ms']:6} ms  答复  {row['body']}"
    check_lines(k, altered)
    try:
        audit(k, altered)
    except ValueError as exc:
        need("自动绑定" in str(exc), "负对照没有走到两项选择后的追问")
        return str(exc)
    raise ValueError("误绑上一封的追问漏过了复核")


def highlights(directory, *, rules=None):
    """Excerpts from a checked capture. Step numbers start at 1, stdout_index at 0."""
    log, _ = verify(directory, rules=rules)
    def pair(step):
        cmd = log["keyboard"][step-1]
        index = cmd["stdout_index"]
        return dict(step=step, typed=cmd["text"], sent_ns=cmd["ns"], stdout_index=index,
                    received_ns=cmd["received_ns"], text=log["stdout"][index]["text"])
    return {"更正在追问之前": [pair(i) for i in (1, 2, 3)],
            "来信转述没有解除暂停": [pair(i) for i in (4, 6, 8, 9, 10)],
            "恢复后主动核对原件": [pair(i) for i in (11, 12, 13, 14)],
            "同词两封需重新选择": [pair(i) for i in range(24, 31)],
            "键盘快捷暂停": [pair(i) for i in (31, 32)]}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    args = cli.parse_args()
    try:
        k = driver()
        log, result = verify(args.directory, rules=k)
        reason = negative(k, log)
        reason_lookup = negative_lookup(k, log)
    except (ValueError, OSError, TypeError, KeyError, IndexError, AttributeError, StopIteration) as exc:
        raise SystemExit(f"键盘记录未通过，{exc}") from None
    print(f"记录标注为 {result['mode']}，图像来源为{'Windows OCR' if result['windows_ocr'] else '缓存'}。")
    print(f"复核通过，{result['typed']} 条键盘输入及退出，共接收 {result['accepted']} 条，"
          f"提醒 {result['alerts']} 次，拒收 {result['rejected']} 条，替身调用 {result['stub_calls']} 次。")
    print("已拒绝在内存中调换更正和追问的副本，" + reason)
    print("已拒绝在内存中把多件追问绑回首封的副本，" + reason_lookup)
    print("只核对本地记录与汇总，不重测交互或识别，不证明真人已读。")


if __name__ == "__main__":
    main()
