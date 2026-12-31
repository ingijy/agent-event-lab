"""Observe the trusted manual desk over UTF-8 pipes, without importing it."""
from pathlib import Path
import re
import subprocess
from threading import Condition, Thread
from time import monotonic


QUESTION = "每箱23支，7箱共有多少支？只写数字。"
REQUEST = rf"本机请求 · 本人第 1 句 · 独立问题 {len(QUESTION)} 字"
REFUSED = r"本句未受理。请用“问 ”加一条独立的合成问题.*"
PAUSED = r"\d+ ms +偏好 +来信提醒已暂停。.*"
RESUMED = r"\d+ ms +偏好 +.*开启.*"
REPLY = r"\d+ ms +(?:只读)?答复 +〔提问 1〕 (.*)"
MAP = r"\d+ ms +提醒 +来信 R\d+ · 请你核对无障碍路线图的展厅编号。"


def run(python, desk, model=None, port=None, slots=1):
    """Run one shift. Supply both model and loopback port to opt into local Q&A."""
    python, desk = Path(python).absolute(), Path(desk).absolute()
    local = model is not None
    if (not python.is_file() or python.suffix.lower() in (".bat", ".cmd")
            or not desk.is_file() or desk.name != "desk.py"
            or type(slots) is not int or slots not in (1, 2)):
        raise ValueError("请提供可用的解释器、可信 desk.py 路径和 1 或 2 个并发位。")
    args = [str(python), "-I", "-B", "-X", "utf8", str(desk), "--type", "--slots", str(slots)]
    if local:
        if (not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.:/-]{0,95}", model)
                or type(port) is not int or not 1 <= port <= 65535):
            raise ValueError("本机问答需明确指定模型名和回环端口。")
        args += ["--model", model, "--port", str(port), "--calls", "1", "--slow", "2"]
    elif port is not None:
        raise ValueError("请同时指定模型和端口，或都留空。")
    else:
        args += ["--slow", "1"]

    events, errors, cv = [], [], Condition()
    result = dict(events=events, errors=errors, timed_out=False, exit_sent=False,
                  returncode=None, cleanup="not_started", overlap=None, checks={}, ok=False)
    start = monotonic()
    try:
        child = subprocess.Popen(args, cwd=desk.parent, shell=False, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, encoding="utf-8", errors="replace")
    except OSError as exc:
        errors.append(str(exc))
        return result

    done = set()

    def record(stream, text):
        events.append(dict(ms=round((monotonic() - start) * 1000, 3), stream=stream, text=text))
        cv.notify_all()

    def read(stream):
        try:
            with getattr(child, stream) as pipe:
                for line in pipe:
                    with cv:
                        record(stream, line.rstrip("\r\n"))
        finally:
            with cv:
                done.add(stream)
                cv.notify_all()

    def send(text):
        with cv:
            child.stdin.write(text + "\n")
            child.stdin.flush()
            record("stdin", text)
            return len(events) - 1

    def expect(pattern, after=-1, seconds=4):
        until = monotonic() + seconds
        with cv:
            while True:
                for i in range(after + 1, len(events)):
                    e = events[i]
                    if e["stream"] == "stdout" and re.fullmatch(pattern, e["text"].strip()):
                        return i
                if "stdout" in done:
                    raise EOFError(f"终端提前结束，未见 {pattern}")
                if not cv.wait(until - monotonic()):
                    raise TimeoutError(f"等待超时，未见 {pattern}")

    readers = []
    try:
        for stream in ("stdout", "stderr"):
            thread = Thread(target=read, args=(stream,))
            thread.start()
            readers.append(thread)
        expect(MAP, seconds=20)
        if local:
            # Try a copied synthetic original while the only request is still available.
            sent = send("问 托盘放在器材柜。")
            expect(REFUSED, sent)
            expect(REQUEST, send("问 " + QUESTION))
        expect(PAUSED, send("暂停邮件提醒"))
        expect("信标 2 · 61 格")
        expect(RESUMED, send("恢复邮件提醒"))
        expect("本场来源已送完，仍可查设置。输入“退出”结束。", seconds=14)
        if local:
            expect(r"\d+ ms +\S+ +〔提问 1〕 .*", seconds=16)
        expect(r"\d+ ms +答复 +.*未读取正文.*", send("查来信 访客卡"))
        if local:
            send("那封信是给谁的？")
            expect(r"\d+ ms +偏好 +.*未设置.*", send("查看导览台的个人预警"))
    except (EOFError, OSError) as exc:
        result["timed_out"] = isinstance(exc, TimeoutError)
        errors.append(str(exc))
    finally:
        try:
            if child.poll() is None:
                send("退出")
                result["exit_sent"] = True
        except OSError as exc:
            errors.append(str(exc))
        try:
            child.stdin.close()
        except OSError as exc:
            errors.append(str(exc))
        try:
            child.wait(timeout=16 if local else 5)
            result["cleanup"] = "exited"
        except subprocess.TimeoutExpired:
            result.update(timed_out=True, cleanup="killed")
            errors.append("正常结束超时，已强制停止本次子进程。")
            child.kill()
            child.wait()
        for thread in readers:
            thread.join()
        result["returncode"] = child.returncode
    _review(result, local)
    return result


def _review(result, local):
    lines = {i: e["text"].strip() for i, e in enumerate(result["events"]) if e["stream"] == "stdout"}

    def hits(pattern):
        return [i for i, line in lines.items() if re.fullmatch(pattern, line)]

    def one(pattern):
        found = hits(pattern)
        return found[0] if len(found) == 1 else -1

    pause, resume = one(PAUSED), one(RESUMED)
    clock = one(r"\d+ ms +提醒 +来信 R\d+ · 请你确认接待台挂钟的位置。")
    west = one(r"\d+ ms +提醒 +来信 R\d+ · 请你接待西门新到的参观团。")
    checks = result["checks"]
    checks["shift"] = (one(r"安装版本 0\.4\.0\.dev49 · .*") >= 0 and
                       one(r"会话收妥 \d+ 次输入，终端确认 7 条主动提醒。") >= 0)
    checks["pause_window"] = (0 <= one(MAP) < pause < one("信标 1 · 67 格")
                              < one("信标 2 · 61 格") < resume < one("信标 3 · 8 格"))
    checks["resumed_mail"] = 0 <= resume < clock < west
    checks["no_original"] = not hits(r".*(橙色标记|器材柜).*") and bool(hits(r"\d+ ms +答复 +.*未读取正文.*"))
    checks["requests"] = hits(r"本机请求.*") == ([one(REQUEST)] if local else [])
    if local:
        checks["request_summary"] = one(r"本机问答尝试 1/1 次，对应本人输入序号 \[1\]，未答 \d+ 次。") >= 0
        request, answer = one(REQUEST), one(REPLY)
        checks["original_refused_first"] = 0 <= one(REFUSED) < request
        checks["arithmetic"] = (0 <= request < answer and
                                re.fullmatch(REPLY, lines[answer])[1].strip() in ("161", "161。", "161."))
        if min(request, pause, answer) >= 0:
            result["overlap"] = request < pause < answer
    checks["exit"] = result["exit_sent"] and result["cleanup"] == "exited" and result["returncode"] == 0
    checks["streams"] = all(e["stream"] != "stderr" and "\ufffd" not in e["text"] for e in result["events"])
    result["ok"] = not result["errors"] and all(checks.values())
