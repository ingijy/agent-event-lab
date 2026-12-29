"""在同一次本机会话里接收办公消息、进程退出码、日历图片与温度样本。"""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
import time

from .live import ONCE_NOTICE, WorkshopInbox, console_input, send_image, simulated_image, stub
from .proof import run_check
from .sensor import post_readings
from .session import Session
from .windows_board import read_board

HERE = Path(__file__).resolve().parent / "samples"
QUESTIONS = (
    (165, "chat", "现在去哪个门？"),
    (680, "chat", "上一封来信的原文是什么？"),
    (1020, "chat", "当前探头温度是多少？"),
    (1510, "chat", "当前探头温度是多少？"),
    (1580, "control", "先别给我发任何提醒了"),
    (1930, "chat", "现在的提醒设置是什么？"),
    (2020, "chat", "查看来信"),
    (2140, "control", "恢复全部提醒"),
    (2550, "chat", "现在去哪个门？"),
)


def exercise(*, actual_ocr, sample, missing, interactive, out=None, method="rule_first", slots=1,
             track_mail=False, allow_once=False):
    """Only the prewritten, synthetic trial can be exported."""
    if interactive and out is not None:
        raise ValueError("交互模式不导出本人输入。")
    if sample not in {"hot", "retry"}:
        raise ValueError("只接受随附的两份模拟流。")
    path = HERE / (sample + ".jsonl")
    if path.resolve() != path:
        raise ValueError("探头样本必须在安装目录内。")
    if out is not None:
        out = Path(out)
        if str(out).replace("\\", "/").startswith("//") or out.exists() or not out.parent.is_dir():
            raise ValueError("录制请指定本机尚不存在的目录，父目录须已存在。")

    print("本机运行校样子进程。办公消息和外设探头均为合成数据。")
    print("实际识别包内日历图片，不会读取你的屏幕。" if actual_ocr else "日历来自包内图片的缓存识别结果。")
    print("仅使用规则和离线替身。" + ("演示消息会陆续到达，你可以随时输入。" if interactive else "脚本会提问、暂停再恢复。"))
    print("本例的告警在连续三次达到 32℃ 后触发，回到 29℃ 或以下才解除。")
    print("提醒策略", method, flush=True)

    inbox = WorkshopInbox()
    session = Session(inbox, method, capture=out is not None, slots=slots, track_mail=track_mail,
                      allow_once=allow_once)

    def at(t):
        while (ms := t - inbox.clock()) > 0:
            time.sleep(ms / 1000)

    def process():
        at(90)
        record = run_check(not missing)
        inbox.post(record["source"], record["key"], record["seq"], record["value"])
        return record

    def readings():
        with path.open(encoding="utf8") as stream:
            return post_readings(inbox, stream, start_ms=900)

    def office():
        at(40)
        inbox.post("organizer", "gate", 1, "北门")
        for n in range(1, 161):
            at(100 + (26 if interactive else 6) * n)
            inbox.post("group", "line" + str(n), 1, "目录已归档 " + str(n))
        if interactive:
            inbox.post("inbox", "next", 1, "@我 请把已经签好字的表格交给场务。")
            return
        at(1690)
        inbox.post("inbox", "hold", 1, "@我 前台转述说要恢复全部提醒。")
        at(1730)
        inbox.post("inbox", "quiet", 1, "@我 请补一盒订书钉。")
        at(1850)
        inbox.post("inbox", "quiet", 2, "撤回")
        at(2260)
        inbox.post("inbox", "finish", 1, "@我 请把签收单放入蓝色文件夹。")

    def script():
        for i, (t, kind, text) in enumerate(QUESTIONS, 1):
            at(t)
            inbox.post(kind, "prefs" if kind == "control" else "demo", i, text)

    # The keyboard owns the foreground. Never start the scripted user's lane
    # in the interactive mode, even if we have not seen a manual command yet.
    with ThreadPoolExecutor(max_workers=6) as pool:
        consumer = pool.submit(session.run, stub, max_calls=60)
        try:
            messages = pool.submit(office)
            process_result = pool.submit(process)
            adapter = pool.submit(readings)
            picture = pool.submit(send_image, inbox, read_board if actual_ocr else simulated_image)
            if interactive:
                print("个人输入不导出。终端可能留有历史。")
                if allow_once:
                    print("先等带毫秒数的北门集合提醒，再输入 /停，等偏好回执。")
                    print("再逐行输入“来信 @我 折页交给小田”“只查一次来信 折页”“查来信 折页”“/查”。")
                else:
                    print("看见北门后，试发“公告 取消”，先等助手主动更正。")
                    print("现在由你决定是否暂停。主动查件用“回查来信”，仅查仍有效的本轮直接来信。")
                print("这里只使用虚构材料。输入“退出”结束。", flush=True)
                console_input(inbox)
            else:
                pool.submit(script).result()
            messages.result()
            photo = picture.result()
            proof = process_result.result()
            sensor = adapter.result()
        finally:
            inbox.close()
        result = consumer.result()
    ingress = inbox.status()
    print("本机校验退出码", proof["code"], "（样例缺页）" if proof["code"] else "（样例完整）",
          "旧图识别为", photo.value, "（只作来源记录）。探头输入", sensor, "接收", ingress["accepted"],
          "拒收", ingress["rejected"], "提醒", result["alerts"], "替身调用", result["calls"])
    if out is not None:
        from .replay import save
        detail = dict(sample=sample, synthetic_probe=True, ocr="windows" if actual_ocr else "cache",
                      machine=proof, screen=asdict(photo), ingress=ingress, overrides=inbox.superseded)
        key = save(session, out, detail=detail)
        print("采集摘要", key, flush=True)
    return result


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--windows-ocr", action="store_true", help="用 Windows 识别包内图片，默认复用缓存")
    cli.add_argument("--sample", choices=("hot", "retry"), default="hot", help="合成探头持续高温或包含重投")
    cli.add_argument("--proof", choices=("missing", "complete"), default="missing", help="校样缺页或完整")
    cli.add_argument("--method", choices=("focus", "rule_first"), default="rule_first", help="默认采用 rule_first")
    cli.add_argument("--allow-once", action="store_true", help="仅在可信本人交互中允许单次查阅")
    cli.add_argument("--track-mail", action="store_true", help="给受信的版本化来信编号并提醒旧件失效")
    cli.add_argument("--slots", type=int, choices=(1, 2), default=1, help="模型请求并发上限")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--interactive", action="store_true", help="用自己的输入替代脚本中的全部提问与偏好")
    mode.add_argument("--save", type=Path, metavar="NEW_DIRECTORY", help="在本机新目录保存本次合成回放和收件记录")
    args = cli.parse_args()
    if args.allow_once:
        if not args.interactive:
            cli.error("--allow-once 需要本人 --interactive 交互")
        print(ONCE_NOTICE, flush=True)
    try:
        if args.interactive:
            print("交互默认使用 rule_first。实验模式 focus 在一例分工更正中漏掉本人任务。", flush=True)
        exercise(actual_ocr=args.windows_ocr, sample=args.sample, missing=args.proof == "missing",
                 interactive=args.interactive, out=args.save, method=args.method, slots=args.slots,
                 track_mail=args.track_mail, allow_once=args.allow_once)
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        raise SystemExit(f"本轮无法完成，{exc}") from None


if __name__ == "__main__":
    main()
