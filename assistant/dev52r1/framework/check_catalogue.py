"""用两份仅测点名称不同的合成样本逐条核对 desk.py 的实际收件。"""
import argparse
import hashlib
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
import sys
from threading import Thread
from time import monotonic


HERE = Path(__file__).resolve().parent
ORIGINAL = "ad773f12278fd66eaea7f0e19ffce5edd414bfc1ae55c1b46027794038423bf1"
RECEIPT = re.compile(r"\s*\d+\s*ms\s+(\S+)\s+(.+)")
LIMIT = 15  # 每步防止子进程失去响应。不按显示的毫秒数评分。


def samples(folder):
    plain = folder / "two_points.json"
    marked = HERE / "two_locations.json"
    if any(not p.is_file() or p.stat().st_size > 4096 for p in (plain, marked)):
        raise RuntimeError("请检查原目录的 two_points.json 和脚本旁的 two_locations.json。")
    raw = plain.read_bytes()
    if hashlib.sha256(raw).hexdigest() != ORIGINAL:
        raise RuntimeError("请使用随包原版 two_points.json。")
    expected = raw.decode("utf-8")
    for location in ("东机", "西机"):
        expected = expected.replace(location + "冲压次数（次）", location + " · 冲压次数（次）")
    if marked.read_bytes() != expected.encode("utf-8"):
        raise RuntimeError("对照文件只能在两项 readings 的位置和量名之间加入空格、中点、空格。")
    return ((plain, ""), (marked, " · "))


def collect(stream, lines):
    try:
        for line in stream:
            lines.put(line.rstrip("\r\n"))
    finally:
        lines.put(None)


def check(proc, route, separator):
    lines = Queue()
    Thread(target=collect, args=(proc.stdout, lines), daemon=True).start()
    receipts = []
    errors = []

    def reading(point, place, number):
        return (f"测点读数  {point} · {place}机{separator}冲压次数（次） · 最近上报 {number}。"
                "来源未声明有效期。该值未达到告警条件。")

    def step(command, *expected, batch=None):
        name = f"{route} / {command or '启动'}"
        if command:
            print(command, file=proc.stdin, flush=True)
        waiting = list(expected)
        deadline = monotonic() + LIMIT
        while waiting or batch or command == "退出":
            try:
                line = lines.get(timeout=max(0, deadline - monotonic()))
            except Empty:
                raise RuntimeError(f"{name} 等待超时，请检查安装和终端输出。") from None
            if line is None:
                if command == "退出" and not waiting and proc.wait(timeout=LIMIT) == 0:
                    return
                raise RuntimeError(f"{name} 提前结束，请用随包安装环境检查 desk.py。")
            if batch and line == batch:
                batch = None
                continue
            match = RECEIPT.fullmatch(line)
            if not command and not match and not line.startswith(("已提交第", "未完成本轮")):
                continue  # 启动帮助
            if match:
                line = f"{match[1]}  {match[2]}"
                receipts.append(line)
                print(f"{name} → {line}", flush=True)
            elif command != "退出":
                raise RuntimeError(f"{name} 终端异常输出 {line!r}")
            if not waiting or (command == "退出" and match):
                raise RuntimeError(f"{name} 多出一条输出 {line!r}")
            want = waiting.pop(0)
            if want is None:
                if not (line.startswith("选择测点  ") and "M1" in line and "M2" in line
                        and "东机" in line and "西机" in line and "一分钟内" in line
                        and "下一句直接回复位置名" in line and not re.search(r"37|52|63", line)):
                    errors.append(f"{name} 应提示两台机器和下一句补位置的时限，不能先给读数。")
            elif line != want:
                errors.append(f"{name} 应收到 {want!r}，实收 {line!r}")


    empty = "事项  本页没有已核实的可读待办。"
    step("", batch="已提交第 1/3 批，共 3 条。")
    step("查读数 M1", reading("M1", "东", 37))
    step("查读数 M2", reading("M2", "西", 52))
    step("查看待办", empty)
    step("查来信 铅封", "提问  对话 · 查来信 铅封",
         "答复  知会副本 · 未指定你经办。只匹配一封。当前来信 R1 原文「请复核模具铅封。」")
    step("下一批", "提醒  事项 R2 · 请复核模具铅封。", batch="已提交第 2/3 批，共 2 条。")
    step("查读数 M2", reading("M2", "西", 63))
    step("查看待办", "待办  R2 · 请复核模具铅封。")
    step("下一批", "更正  事项 R2 来源确认该事项已完成。无需再按旧要求处理。",
         batch="已提交第 3/3 批，共 1 条。")
    step("查看待办", empty)
    step("东机冲压次数是多少？", reading("M1", "东", 37))
    step("冲压次数是多少？", None)
    # Both forms share a declared metric. An immediate answer can fill
    # the missing location. Intervening commands end that choice.
    step("西机", reading("M2", "西", 63))
    step("冲压次数是多少？", None)
    step("查看待办", empty)
    step("西机", "选择测点  没有读取或修改。这里只能核对最近上报，不能调设备、查历史或预测。"
         f"请按编号选择测点。M2 西机{separator}冲压次数（次）。输入要查的 M 号。")
    step("M2", reading("M2", "西", 63))
    step("退出", f"会话结束。实收 {len(receipts)} 条，模型请求 0 次，未回答 0 次。")
    if errors:
        raise RuntimeError("\n".join(errors))
    return receipts


def run(folder, sample, route, separator):
    desk = folder / "desk.py"
    if not desk.is_file():
        raise RuntimeError("请指定包含 desk.py 的配套 framework 目录。")
    args = [sys.executable, "-I", "-B", "-X", "utf8", "-u", str(desk),
            "--data", str(sample), "--route", route]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, encoding="utf-8") as proc:
        try:
            return check(proc, f"{sample.stem} / {route}", separator)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--framework", type=Path, default=HERE,
                        help="受信任的试用包 framework 绝对目录，默认取脚本所在目录")
    folder = parser.parse_args().framework
    if not folder.is_absolute():
        parser.error("--framework 须为绝对目录")
    try:
        cases = samples(folder)
    except (OSError, RuntimeError) as exc:
        sys.exit(f"核对失败。{exc}")
    failures = []
    for sample, separator in cases:
        results = {}
        for route in ("notify", "refresh"):
            try:
                results[route] = run(folder, sample, route, separator)
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                failures.append(f"{sample.name} / {route} 核对失败。{exc}")
        if len(results) == 2:
            if results["notify"] != results["refresh"]:
                failures.append(f"{sample.name} 两个入口实收内容或顺序不同。")
            else:
                print(f"{sample.name} 两路各实收 {len(results['notify'])} 条，内容与顺序相同。")
    if failures:
        sys.exit("\n".join(failures))
    print("四次核对通过，模型请求均为 0。两种名称紧接着补西机均读到 63。中途查待办后须再确认 M2。")


if __name__ == "__main__":
    main()
