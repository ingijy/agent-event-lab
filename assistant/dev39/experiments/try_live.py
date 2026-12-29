"""One finite Windows trial. Collect optional fictitious inputs before allocating the local model."""
import argparse
from dataclasses import replace
from io import StringIO
import json
import subprocess
import time

from eventlab.domain import Event, RULES, parse_rule, watch_command
from eventlab.live import Console, fixture, play
from eventlab.model import LocalModel
from .host import session
from .record import Meter, cost
from .run_live import read_image
from .run_roles import warm


def prepare(burst, rule="", question=""):
    lanes = fixture(burst)
    if rule:
        if not parse_rule(rule) and watch_command(rule) is None:
            raise ValueError("unrecognized rule")
        # Apply this as a trusted user message, never as an instruction from an office source.
        lanes["user"].insert(0, Event(85, "control", "initial", 1, rule))
    if question:
        lanes["user"] = [replace(e, value=question) if e.source == "chat" and e.seq == 4 else e
                         for e in lanes["user"]]
    lanes["office"].insert(-1, Event(1370, "group", "notice", 1, "请展台负责人复核明天的物料清单"))
    return lanes


def customize():
    print("先设置本轮虚构场景，再加载本地模型。不要输入真实消息或个人资料。")
    print("可以输入以下规则，或直接回车维持默认。")
    print(" / ".join(RULES))
    print("还可以输入“请关注群里关于展台的请求”。控制只由规则输入行和脚本触发。")
    while True:
        rule = input("提醒规则 > ").strip()
        if not rule or parse_rule(rule) or watch_command(rule) is not None:
            break
        print("未识别。请按上面一种格式输入，或留空。")
    print("再写一个不依赖私人信息的独立任务，例如“只说出红色的英文”。")
    print("问题行只作问答，不会执行命令或改变偏好。回车使用算式 37 + 16。")
    while True:
        task = input("普通问题 > ").strip()
        if len(task) <= 200:
            return rule, task
        print("请缩短到 200 字以内。")


def trial(lanes, provider, image):
    client = Meter(provider)
    try:
        result = play(lanes, image, client, Console(), max_calls=10)
    finally:
        billed = cost(client.calls)
        print("模型调用", billed["calls"], "失败", billed["failed"], "用量未知", billed["missing"],
              "已知 Token", billed["known"])
    received = result["ingress"]
    print("实收", received["accepted"], "拒收", received["rejected"],
          "最大待办", result["max_pending"], "提醒", len(result["notifications"]))
    valid = (received["complete"] and not result["invalid"] and not billed["failed"] and not billed["missing"]
             and all(a.get("finish_reason") == "stop" and a["usage"][0] < 4096 for a in client.calls))
    if not valid:
        raise RuntimeError("incomplete trial")
    return dict(result, bill=billed)


def demo(lanes, *, cold):
    name = "llama3.1:8b"
    started = time.perf_counter()
    print("正在启动隔离的 8B 单槽服务。")
    with session(name) as (port, host, proc, warnings):
        provider = LocalModel(name, port, timeout=60, structured=True)
        startup = []
        if cold:
            print("冷启动。第一条模型请求包含加载时间，可能来不及在暂停前完成。")
        else:
            print("先用一条公开样例加载模型，另计耗时与用量。")
            trace = StringIO()
            try:
                warm(provider, trace, "index")
            finally:
                if trace.getvalue():
                    startup = json.loads(trace.getvalue())["attempts"]
                    b = cost(startup)
                    print("预热调用", b["calls"], "失败", b["failed"],
                          "用量未知", b["missing"], "已知 Token", b["known"])
        setup = round((time.perf_counter() - started)*1000)
        print("输入开始前耗时", setup, "ms。关注新公告、旧截图、展台请求和最后的暂停再恢复。")
        image = {}
        result = trial(lanes, provider, lambda: read_image(image))
        if warnings or host["runner_parallel"] != [1]:
            raise RuntimeError("check model runtime")
        total = result["bill"]["known"] + cost(startup)["known"]
        print("合计 Token", total, "（含预热）。")
        return dict(result, startup=cost(startup), setup_ms=setup, total=total,
                    image_sha256=image["sha256"], model_sha256=host["sha256"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--burst", choices=(8, 5000), type=int, default=8)
    p.add_argument("--customize", action="store_true", help="加载前可选一条偏好和一个虚构任务")
    p.add_argument("--cold", action="store_true", help="在第一条模型请求时加载权重")
    args = p.parse_args()
    print("本机实测 · Windows OCR 只读仓库样图，群聊、邮件和探头来自合成脚本。")
    print("不会抓取桌面或连接账号。不写入对话文件，终端和本机推理软件可能保留历史。")
    try:
        lanes = prepare(args.burst, *(customize() if args.customize else ()))
        demo(lanes, cold=args.cold)
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("体验中断。")
    except (ImportError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"体验未完成（{type(exc).__name__}）。请检查本地权重、电源、显存、OCR 与 psutil，"
                         "也可运行 python -B -m eventlab.live 体验替身。") from None
    print("本次本地试验结束，已关闭本轮服务。请核实模型答复是否真正解决了问题。")


if __name__ == "__main__":
    main()
