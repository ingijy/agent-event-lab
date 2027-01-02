"""用装好试用包的 Python 运行 -I -B -X utf8 tests/console_recipe.py。只用合成消息。"""
from queue import Empty, Queue
import re
import subprocess
import sys
from threading import Thread
from time import monotonic


# 只接受一行完整引导。允许旧版缺一步，以便实测其余步骤并报告两种故障。
OFFER = re.compile(
    r'(?:分行试发|再逐行输入)“来信 @我 ([\u4e00-\u9fff]{1,40})”“只查一次来信 ([\u4e00-\u9fff]{1,20})”'
    r'(“查来信 \2”)?“/查”。'
)
RECEIPT = re.compile(r' *(\d+) ms  (\S+)  (.+)')


def recipe(lines):
    offers = [s for s in lines if s.startswith(("分行试发", "再逐行输入"))]
    match = OFFER.fullmatch(offers[0]) if len(offers) == 1 else None
    if not match or match[2] not in match[1]:
        raise ValueError("未看到唯一且可安全试发的引导，或查词与信文不符。")
    # 仅从白名单取正文与查词，指令和进程参数均由测试构造。
    return "@我 " + match[1], match[2], bool(match[3])


def drive(child):
    rows = Queue()
    errors = []
    deadline = monotonic() + 30

    def read_out():
        try:
            for line in child.stdout:
                rows.put(line.rstrip("\n"))
        except (OSError, UnicodeError) as error:
            errors.append(error)
        finally:
            rows.put(None)

    def read_err():
        try:
            errors.extend(child.stderr)
        except (OSError, UnicodeError) as error:
            errors.append(error)

    out = Thread(target=read_out, daemon=True)
    err = Thread(target=read_err, daemon=True)
    out.start()
    err.start()

    def read():
        try:
            return rows.get(timeout=max(0, deadline - monotonic()))
        except Empty:
            raise TimeoutError("等待本轮终端输出超过 30 秒。") from None

    def send(command):
        print("输入", command, flush=True)
        child.stdin.write(command + "\n")
        child.stdin.flush()

    def receive():
        line = read()
        if line is None:
            raise ValueError("终端提前结束，请确认本环境已安装试用包。")
        print(line)
        return line

    intro = []
    proof = form = False
    while not (proof and form):
        line = receive()
        row = RECEIPT.fullmatch(line)
        if not row:
            intro.append(line)
        elif row[2] == "提醒":
            proof |= "校样乙" in row[3] and "缺页" in row[3]
            form |= "表格交给场务" in row[3]
    if not any("再输入 /停，等偏好回执。" in line for line in intro):
        raise ValueError("未看到先暂停的引导。")
    body, key, ordinary = recipe(intro)
    failures = []
    if not ordinary:
        failures.append("引导漏了普通追问，由自测按同一查词补问。")
        print(failures[-1])

    def receipt(kind):
        row = RECEIPT.fullmatch(receive())
        if not row or row[2] != kind:
            raise ValueError("未按顺序收到" + kind + "，或暂停后有额外输出。")
        return row[3]

    def ask(command, question):
        send(command)
        if receipt("提问") != "对话 · " + question:
            raise ValueError("收到的提问与本步不符。")
        return receipt("答复")

    send("/停")
    if receipt("偏好") != "规则已生效 · 暂停所有提醒":
        raise ValueError("没有收到全停回执。")
    send("来信 " + body)
    if not receive().startswith("已送入一条模拟来信。"):
        raise ValueError("模拟来信未确认送入。")
    once = "只查一次来信 " + key
    answer = ask(once, once)
    if not re.fullmatch(r"只查一次，提醒设置未变。当前来信 R[1-9]\d* 原文「" + re.escape(body) + "」", answer):
        failures.append("单次查阅未收到刚发的完整原文。")
    again = "查来信 " + key
    answer = ask(again, again)
    if (body in answer or not re.fullmatch(r"(?:来信提醒已暂停|来信仍暂停)，未读取正文。"
                                            r"(?:保留暂停只查一封，可输入|可用)“只查一次来信 关键词”。", answer)):
        failures.append("普通追问没有保持拒读。")
    if ask("/查", "现在的提醒设置是什么？") != "已暂停所有提醒。":
        failures.append("查设置未确认仍为全停。")

    send("退出")
    child.stdin.close()
    summary = receive()
    if not summary.startswith("本机校验退出码 ") or " 拒收 0 " not in summary or read() is not None:
        failures.append("结束时出现额外输出、缺少汇总或有拒收。")
    code = child.wait(timeout=5)
    out.join(2)
    err.join(2)
    if code or errors or err.is_alive() or out.is_alive():
        failures.append("演示进程未正常结束或标准错误有输出。")
    if failures:
        raise ValueError("".join(failures))


def main():
    command = [sys.executable, "-I", "-B", "-X", "utf8", "-m", "eventlab.demo",
               "--interactive", "--allow-once"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, encoding="utf-8", shell=False) as child:
        try:
            drive(child)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
    print("通过。两封自动提醒到达后，按引导只读一次，普通追问拒读，提醒仍暂停。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        sys.exit(f"引导自测未通过，{exc}")
