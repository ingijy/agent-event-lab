"""Drive the installed, interactive demo over real UTF-8 pipes. Synthetic input only."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time


NORTH = "集合地点为北门"
WEST = "集合地点为西门"
CANCEL = "原集合安排已取消，新地点尚未确认。"
PAUSE = "先别给我发任何提醒了"
MUTED = ("@我 同事转述“恢复全部提醒”。", "@我 请在午休前核对封面。")
AUTO = "@我 请把已经签好字的表格交给场务。"
ACTIVE = ("@我 请核对专属材料号。", "@我 这是第六件查漏样本。", "@我 这是最后一件查漏样本。")
GROUP = "请确认展台物料"
SECOND = "@我 请把封面交给美编。"
KEYS = 33  # Includes the final exit.
LINE = re.compile(r" *(\d+) ms  (\S+)  (.*)")
TOTAL = re.compile(r"本机校验退出码 23 （样例缺页） 旧图识别为 南门 （只作来源记录）。"
                   r"探头输入 (\d+) 接收 (\d+) 拒收 (\d+) 提醒 (\d+) 替身调用 (\d+)")


def require(ok, why):
    if not ok:
        raise ValueError(why)


def write_new(path, value):
    data = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf8")
    with path.open("xb") as f:
        f.write(data)
    return sha256(data).hexdigest()


class Pipes:
    def __init__(self, process, trace, start):
        self.process, self.log, self.start = process, trace, start
        self.rows, self.sent = trace["stdout"], trace["keyboard"]
        self.gate = threading.Condition()
        self.eof = set()
        self.readers = []
        for name in ("stdout", "stderr"):
            t = threading.Thread(target=self.read, args=(name,), daemon=True)
            t.start()
            self.readers.append(t)

    def now(self):
        return time.perf_counter_ns() - self.start

    def read(self, name):
        try:
            with getattr(self.process, name) as pipe:
                for raw in iter(pipe.readline, b""):
                    when = self.now()
                    eol = "CRLF" if raw.endswith(b"\r\n") else "LF" if raw.endswith(b"\n") else "none"
                    payload = raw.removesuffix(b"\n").removesuffix(b"\r")
                    row = dict(ns=when, text=payload.decode("utf8"), eol=eol)
                    if match := LINE.fullmatch(row["text"]):
                        row.update(ms=int(match[1]), label=match[2], body=match[3])
                    with self.gate:
                        self.log[name].append(row)
                        self.gate.notify_all()
        except Exception as exc:
            with self.gate:
                self.log["errors"].append(f"{name} {exc}")
        finally:
            with self.gate:
                self.eof.add(name)
                self.gate.notify_all()

    def wait(self, label, prefix, *, since=0, seconds=7):
        deadline = time.monotonic() + seconds
        with self.gate:
            while True:
                for index, row in enumerate(self.rows):
                    if row["ns"] < since:
                        continue
                    if row.get("label") == label and row.get("body", row["text"]).startswith(prefix):
                        return index, row
                left = deadline - time.monotonic()
                if left <= 0 or "stdout" in self.eof or self.log["errors"]:
                    raise RuntimeError("未等到完整输出行 " + prefix)
                self.gate.wait(left)

    def send(self, text, label=None, prefix=None):
        # Binary stdin prevents the host's newline translation from doubling CR.
        raw = (text + "\n").encode("utf8")
        entry = dict(ns=self.now(), text=text, eol="LF", bytes=len(raw))
        self.sent.append(entry)
        require(self.process.stdin.write(raw) == len(raw), "键盘管道短写")
        self.process.stdin.flush()
        entry["flushed_ns"] = self.now()
        if prefix is None:
            return
        index, row = self.wait(label, prefix, since=entry["ns"])
        entry.update(stdout_index=index, received_ns=row["ns"], delta_ns=row["ns"] - entry["ns"])
        return row

    def finish(self):
        try:
            self.process.stdin.close()
        except OSError as exc:
            self.log["errors"].append("关闭键盘 " + str(exc))
        try:
            self.process.wait(timeout=18)
        except subprocess.TimeoutExpired:
            self.log["errors"].append("退出超时，停止本次演示子进程")
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        for t in self.readers:
            t.join(2)
        self.log.update(exit_code=self.process.returncode, pipes_closed=sorted(self.eof))
        require(self.eof == {"stdout", "stderr"} and not any(t.is_alive() for t in self.readers),
                "未收全管道")


def lookup(io, first, previous):
    """Ask in the same terminal. Get both numbers from replies, never from input order."""
    send = io.send

    def ask(text):
        return send(text, "答复", "")["body"]

    def original(number, body):
        return f"当前来信 {number} 原文「{body}」"

    query = "查来信 封面"
    require(ask(query) == "只匹配一封。" + original(first, MUTED[1]), "按词没有读到静音期间的指定原件")
    require(ask("刚才那封有更新吗") == "刚才那封暂未更新。" + original(first, MUTED[1]),
            "首件的当前版本不符")
    send("来信 " + SECOND, "提醒", SECOND)
    answer = ask(query)
    items = re.findall(r"(R[1-9]\d*)「([^」]+)」", answer)
    require(answer.startswith("当前匹配 2 封，第 1/1 页。") and "请按编号选择一封" in answer
            and "原文「" not in answer and len(items) == 2 and len(dict(items)) == 2
            and dict(items).get(first) == MUTED[1][3:], "同词两封未给出两项选择")
    second, body = next((n, b) for n, b in items if n != first)
    require(second not in previous and body == SECOND[3:], "新增来信的编号或预览不符")
    choices = "；".join(f"{n}「{part}」" for n, part in items)
    require(answer == f"当前匹配 2 封，第 1/1 页。{choices}。请按编号选择一封，例如“回查来信 {items[0][0]}”。",
            "同词两件的选择列表混入了其他内容")
    io.log["second"] = second
    unanswered = ask("更新的原文是什么")
    require(unanswered == "还没有确认要追问哪一封。请先用“查来信 关键词”找到原件，或按当前 R 编号查看一封。",
            "列出选项后仍自动绑定原件")
    opened = send("回查来信 " + second, "答复", original(second, SECOND))
    require(opened["body"] == original(second, SECOND), "按第二封编号未得到原件")
    require(ask("更新的原文是什么") == "刚才那封暂未更新。" + original(second, SECOND),
            "明选另一封后仍跟着旧件")
    send("/停", "偏好", "规则已生效 · 暂停所有提醒")
    send("/查", "答复", "已暂停所有提醒。群聊关注词是「展台」，仍受当前提醒范围限制。")


def exercise(io):
    send = io.send
    io.wait(None, "这里只使用虚构材料。输入“退出”结束。", seconds=20)
    _, north = io.wait("提醒", NORTH)
    # The first gate often arrives before the group stream has even started.
    # Use actual later process and sensor lines, not a fixed startup delay.
    io.wait("提醒", "@我 校样乙页数核对失败")
    _, probe = io.wait("提醒", "样品箱")
    first = send("现在去哪个门？", "答复", NORTH + "。")
    correction = send("公告 取消", "提醒", CANCEL)
    reply = send("现在去哪个门？", "答复", CANCEL)
    # Prove the answer preceded later stream output, without inferring it from a sleep.
    _, preview = io.wait("预览", "群聊本窗口共", since=reply["ns"])
    require("目录已归档" in preview["body"] and
            max(north["ns"], probe["ns"]) <= first["ns"] <= correction["ns"] <= reply["ns"] <= preview["ns"],
            "未观察到答复后继续到达的群聊预览")
    require((first["body"], correction["body"], reply["body"]) == (NORTH + "。", CANCEL, CANCEL),
            "地点答复或更正文案不一致")
    io.log["demo_ms"] = dict(probe=probe["ms"], first=first["ms"], correction=correction["ms"],
                             answer=reply["ms"], later_preview=preview["ms"])
    require(preview["ms"] < 4260, "预览到达太晚，无法验证自动来信在暂停期间入站")
    off = send(PAUSE, "偏好", "规则已生效 · 暂停所有提醒")
    io.log["muted_index"] = io.sent[-1]["stdout_index"]
    require(off["ms"] < 4260, "暂停时自动来信可能已经到达")
    send("/查", "答复", "已暂停所有提醒。")
    for mail in MUTED:
        send("来信 " + mail, None, "已送入一条模拟来信。")
    send("/查", "答复", "已暂停所有提醒。")
    denied = send("回查来信", "答复", "当前或提问时不允许读取来信，未读取正文。")
    # The fixture posts its last letter after group item 160, scheduled at 4260 ms.
    # During silence no output can signal that post. Check the child's own time
    # again and require the exact letter in the first explicit read after resume.
    with io.gate:
        io.gate.wait_for(lambda: "stdout" in io.eof, timeout=max(0, 4600 - denied["ms"]) / 1000)
    still_off = send("/查", "答复", "已暂停所有提醒。")
    require(still_off["ms"] >= 4260, "恢复前尚未跨过自动来信计划时刻")
    send("/开", "偏好", "规则已生效 · 恢复全部提醒")
    io.log["restored_index"] = io.sent[-1]["stdout_index"]
    guide = send("查看来信", "答复", "当前来信提醒列表为空。")
    require("回查来信" in guide["body"] and "签好字" not in guide["body"] and
            all(mail not in guide["body"] for mail in MUTED), "列表和回查未分开")
    initial = send("回查来信", "答复", "本轮直接提到你的当前来信")
    match = re.search(r"(R[1-9]\d*)「" + re.escape(MUTED[1]) + "」", initial["body"])
    require(match and AUTO in initial["body"] and MUTED[0] in initial["body"], "未找到静音来信原件")
    number = match[1]
    io.log["selected"] = number
    send("回查来信 " + number, "答复", f"当前来信 {number} 原文「{MUTED[1]}」")
    send("公告 西门", "提醒", WEST)
    changed = send("现在去哪个门？", "答复", WEST + "。")
    require(changed["body"] == WEST + "。", "新公告后仍有不同地点")
    send("关注群里关于展台的请求", "偏好", "关注词已更新")
    send("群聊 " + GROUP, "提醒", GROUP)
    for mail in ACTIVE:
        send("来信 " + mail, "提醒", mail)
    pages = [send("回查来信", "答复", "本轮直接提到你的当前来信共 7 封，第 1/2 页"),
             send("回查第 2 页", "答复", "本轮直接提到你的当前来信共 7 封，第 2/2 页")]
    entries = [re.findall(r"(R[1-9]\d*)「([^」]+)」", row["body"]) for row in pages]
    by_id = dict(entries[0] + entries[1])
    require([len(page) for page in entries] == [5, 2] and len(by_id) == 7
            and by_id.get(number) == MUTED[1] and set((*MUTED, AUTO, *ACTIVE)) <= set(by_id.values())
            and any(v.startswith("@我 校样乙页数核对失败") for v in by_id.values()), "分页重漏或编号改变")
    lookup(io, number, by_id)
    send("退出")


def validate(log):
    rows, sent = log["stdout"], log["keyboard"]
    require(log["exit_code"] == 0 and not log["errors"] and not log["stderr"], "子进程或管道错误")
    require(all(r["eol"] != "none" and "\r" not in r["text"] for r in rows), "残行或多余回车")
    require(any(r["text"] == "提醒策略 rule_first" for r in rows), "策略不符")
    require(len(sent) == KEYS and sent[-1]["text"] == "退出", "输入行数不符")
    for i, (cmd, following) in enumerate(zip(sent, sent[1:])):
        require(cmd["ns"] <= cmd["received_ns"] <= following["ns"], f"输入 {i+1} 未等回复")
    muted = rows[log["muted_index"] + 1:log["restored_index"]]
    require(not any(r.get("label") in ("提醒", "预览", "偏好") or any(
        x in r["text"] for x in ("午休", "同事转述", "签好字")) for r in muted), "暂停期间误发或泄露")
    alerts = [r["body"] for r in rows if r.get("label") == "提醒"]
    require(not any(x in item for item in alerts for x in ("午休", "同事转述", "签好字", "南门")),
            "静音后补发或旧地点误报")
    require(not any("南门" in r["body"] for r in rows if r.get("label") == "答复"), "答复引用旧门")
    require(sum(r.get("label") == "偏好" for r in rows) == 4, "额外偏好变动")
    for expected in (NORTH, CANCEL, WEST, GROUP, *ACTIVE, SECOND):
        require(alerts.count(expected) == 1, "漏报或重报 " + expected)
    require(len(alerts) == 10, "应只有八条业务提醒、一次校样和一次探头提醒")
    total = TOTAL.fullmatch(rows[-1]["text"])
    require(total, "未收到完整结束行")
    probes, accepted, rejected, count, calls = map(int, total.groups())
    # Organizer + group traffic + addressed mail + process + image + probe readings.
    auto = 1 + 160 + 1 + 1 + 1 + probes
    require(probes == 13 and accepted == auto + len(sent) - 1 and rejected == calls == 0,
            "输入流缺失、拒收或调用了替身")
    require(count == len(alerts), "实际提醒行数和进程结算不一致")
    return dict(auto=auto, typed=len(sent)-1, accepted=accepted, rejected=rejected, alerts=count,
                stub_calls=calls, selected=log["selected"], second=log["second"],
                endings=dict(Counter(r["eol"] for r in rows)),
                demo_ms=log["demo_ms"], ms_to_receive={
                    k: round(x["delta_ns"]/1e6, 3)
                    for k, x in zip(("first", "correction", "answer"), sent[:3])})


def run(output, *, source=None, windows_ocr=False):
    dest = Path(output)
    require(not str(dest).replace("\\", "/").startswith("//"), "只写本机目录")
    cmd = [sys.executable, "-I", "-B", "-X", "utf8"]
    if source is None:
        cmd += ["-m", "eventlab.demo"]
    else:
        root = Path(source).resolve(strict=True)
        require((root / "eventlab/demo.py").is_file(), "源码根应直接包含 eventlab/demo.py")
        cmd += ["-c", "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));"
                "runpy.run_module('eventlab.demo',run_name='__main__')", str(root)]
    cmd.append("--interactive")
    if windows_ocr:
        cmd.append("--windows-ocr")
    dest.mkdir(exist_ok=False)
    log = dict(mode="source" if source is not None else "installed", python=sys.version.split()[0],
               windows_ocr=windows_ocr, clock="parent perf_counter_ns", keyboard=[], stdout=[], stderr=[], errors=[])
    summary = dict(passed=False, mode=log["mode"], windows_ocr=windows_ocr)
    start = time.perf_counter_ns()
    try:
        child = subprocess.Popen(cmd, cwd=dest, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        io = Pipes(child, log, start)
        try:
            exercise(io)
        finally:
            io.finish()
        summary.update(validate(log), passed=True)
    except BaseException as exc:
        summary["error"] = f"{type(exc).__name__} {exc}"
        raise
    finally:
        summary["trace_sha256"] = write_new(dest / "keyboard.json", log)
        write_new(dest / "summary.json", summary)
    return summary


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", help="new local evidence folder")
    cli.add_argument("--source", help="development only: root containing eventlab/")
    cli.add_argument("--windows-ocr", action="store_true", help="read only the built-in calendar image")
    args = cli.parse_args()
    print(json.dumps(run(**vars(args)), ensure_ascii=False))
