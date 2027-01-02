"""Drive one local, offline manual desk through pipes. No SDK imports or state reads."""
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic
import json
import re
import subprocess
import sys


REQUEST = "我还没进群的时候，想先看到接驳路线。"
CLEAR = "取消群聊预览优先"
BATCH = "/来一批"
ROW = re.compile(r"^\s*[0-9]+\s*ms\s+(.+?)\s{2,}(.+)$")
OPTION = re.compile(r"先看 [1-9][0-9]{0,15}(?=$|[\s。！？，、；])")


def observe(desk, log):
    desk = Path(desk).resolve(strict=True)
    if not desk.is_file() or desk.name != "desk.py":
        raise ValueError("请传入同一试用包中的 trial/desk.py")
    queue = Queue()
    started = monotonic()
    hard = started + 18
    lines, inputs = log["lines"], log["inputs"]
    step, changed = "ready", started
    done = False

    def read(stream, channel):
        try:
            with stream:
                for line in stream:
                    queue.put((monotonic(), channel, line.rstrip("\r\n")))
        finally:
            queue.put((monotonic(), channel, None))

    def send(text, next_step):
        nonlocal step, changed
        proc.stdin.write(text + "\n")
        proc.stdin.flush()
        step, changed = next_step, monotonic()
        inputs.append(dict(ms=round(1000 * (changed - started)), after=len(lines), text=text))

    def accept(at, channel, text):
        nonlocal done, step, changed
        lines.append(dict(ms=round((at - started) * 1000), stream=channel, text=text))
        if channel != "stdout" or step == "closing":
            return
        if text.strip().startswith("本场来源已送完"):
            done = True
        if step == "ready" and text.strip().startswith("可试"):
            send(REQUEST, "offer")
            return
        row = ROW.match(text)
        if not row:
            return
        label, body = row.groups()
        if (step == "offer" and "接驳路线" in body and "预览" in label + body
                and not push(label) and "可输入" in body):
            choices = OPTION.findall(body)
            if len(choices) == 1 and "设置未变" in body:
                send(choices[0], "setting")
            else:
                log["errors"].append("没有唯一可确认的当场选项")
                step = "ambiguous"
        elif step == "setting" and is_set(body):
            send(BATCH, "first")
        elif step == "first" and preview(label, body):
            send(CLEAR, "clearing")
        elif step == "clearing" and is_clear(body):
            send(BATCH, "second")
        elif step == "second" and preview(label, body):
            step, changed = "background", monotonic()

    cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(desk), "--type", "--slow", "1"]
    proc = subprocess.Popen(cmd, cwd=desk.parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    threads = []
    ended = 0
    try:
        for stream, channel in ((proc.stdout, "stdout"), (proc.stderr, "stderr")):
            thread = Thread(target=read, args=(stream, channel), daemon=True)
            thread.start()
            threads.append(thread)
        while ended != 2:
            now = monotonic()
            if now >= hard:
                log["errors"].append("终端硬超时")
                break
            if step != "closing" and proc.poll() is None:
                pending = now - changed
                # The end of the external stream may precede the second preview.
                if done and step == "background" and background(lines)[0] and len(direct(lines)) >= 2:
                    send("退出", "closing")
                elif now >= hard - 3 or done and pending >= 4:
                    log["errors"].append("未收齐回执，等待阶段 " + step)
                    send("退出", "closing")
            try:
                at, channel, text = queue.get(timeout=0.05)
            except Empty:
                continue
            if text is None:
                ended += 1
            else:
                accept(at, channel, text)
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=max(0, min(1, hard - monotonic())))
        except subprocess.TimeoutExpired:
            log["errors"].append("桌面未自行结束，已停止子进程")
            proc.kill()
            proc.wait(timeout=1)
        log["returncode"] = proc.returncode
        for thread in threads:
            thread.join(timeout=0.3)
            if thread.is_alive():
                log["errors"].append("输出流未关闭")
        while not queue.empty():
            at, channel, text = queue.get_nowait()
            if text is not None:
                lines.append(dict(ms=round((at - started) * 1000), stream=channel, text=text))


def is_set(body):
    return ("群聊预览" in body and "接驳路线" in body and bool(re.search("优先(?:保)?留", body))
            and "设置未变" not in body and "可输入 先看" not in body)


def is_clear(body):
    return bool(re.search(r"已(?:清除|取消|撤销)群聊预览优先", body))


def preview(label, body):
    return ("群聊预览。" in body or "预览" in label and "节选" in body) and not (
        "设置未变" in body or "可输入 先看" in body or is_set(body) or is_clear(body))


def push(label):
    return any(word in label for word in ("提醒", "主动", "告警", "推送", "通知"))


def rows(lines):
    for i, line in enumerate(lines, 1):
        if line["stream"] == "stdout" and (match := ROW.match(line["text"])):
            yield i, *match.groups()


def direct(lines):
    return [i for i, label, s in rows(lines) if push(label) and "有人在服务台等你" in s
            and not preview(label, s)]


def background(lines):
    # Source progress lines, keyboard echoes and previews are not push receipts.
    pushes = [(i, s) for i, label, s in rows(lines) if push(label) and not preview(label, s)]
    proof = {
        "roster": [i for i, s in pushes if "名册" in s and re.search("缺|失败|未通过|异常", s)],
        "low_8": [i for i, s in pushes if "偏低" in s and re.search(r"当前为\s*8\s*格", s)],
        "low_11": [i for i, s in pushes if "偏低" in s and re.search(r"当前为\s*11\s*格", s)],
        "mail": [i for i, s in pushes if "来信" in s and re.search("访客卡|挂钟|西门", s)],
    }
    return all(proof.values()), proof


def judge(log):
    lines, inputs = log["lines"], log["inputs"]
    bg_ok, proof = background(lines)
    sent = [s["text"] for s in inputs]
    marks = [s["after"] for s in inputs]
    out = list(rows(lines))
    proof["done"] = [i for i, x in enumerate(lines, 1) if x["stream"] == "stdout"
                     and x["text"].strip().startswith("本场来源已送完")]
    proof["previews"] = [i for i, label, s in out if preview(label, s)]
    proof["direct"] = direct(lines)
    checks = dict(background=bg_ok, sources_done=bool(proof["done"]),
                  no_private_text=not any("蓝卡密号" in line["text"] for line in lines),
                  offline=any("本场离线" in line["text"] for line in lines)
                  and not any("本机请求 ·" in line["text"] for line in lines),
                  closed=log.get("returncode") == 0 and bool(sent) and sent[-1] == "退出"
                  and any("会话收妥" in line["text"] for line in lines))
    checks["keyboard"] = (len(sent) == 6 and sent[0] == REQUEST and bool(OPTION.fullmatch(sent[1]))
                          and sent[2:] == [BATCH, CLEAR, BATCH, "退出"])
    if checks["keyboard"]:
        ready, offered, set_at, first, clear_at, exit_at = marks
        records = {i: s for i, _, s in out}
        one, two = proof["previews"][:1], proof["previews"][1:]
        checks.update(
            ready=lines[ready - 1]["text"].strip().startswith("可试"),
            unique_offer=OPTION.findall(records.get(offered, "")) == [sent[1]],
            set_ack=is_set(records.get(set_at, "")), clear_ack=is_clear(records.get(clear_at, "")),
            ordered=bool(one and len(two) == 1 and
                         ready < offered < set_at < one[0] == first < clear_at < two[0] <= exit_at),
            priority=bool(one and re.search(r"第\s*1\s*条[^；;]*接驳路线改到西门", records[one[0]])),
            cleared=bool(len(two) == 1 and "西门" not in records[two[0]]
                         and not re.search(r"第\s*1\s*条|优先", records[two[0]])),
            before_exit=bool(proof["done"] and max(proof["done"]) <= exit_at),
            separate_pushes=(len(proof["direct"]) == 2 and
                             set_at < proof["direct"][0] < clear_at < proof["direct"][1] <= exit_at))
    log.update(checks=checks, evidence_lines=proof, passed=all(checks.values()) and not log["errors"])


if __name__ == "__main__":
    log = dict(inputs=[], lines=[], errors=[])
    try:
        if len(sys.argv) != 2:
            raise ValueError("用法 python -I -B -X utf8 use_desk.py trial/desk.py")
        observe(sys.argv[1], log)
    except (Exception, KeyboardInterrupt) as error:
        log["errors"].append(f"{type(error).__name__} {error}")
    judge(log)
    print(json.dumps(log, ensure_ascii=False))
    raise SystemExit(0 if log["passed"] else 1)
