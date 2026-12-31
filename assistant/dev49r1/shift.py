"""开放日印刷间。只停邮件，群里点名、校样缺页和相纸不足还会提醒吗？"""
import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from runpy import run_path
import sys
import time

from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.feeds import board
from eventlab.live import send_image
from eventlab.owner import user_turn
from eventlab.processes import post_check
from eventlab.replay import check, save
from eventlab.session import Mailboxes, Source


# Only the host sets the inbox identity and direct-delivery flag.
FEED = (
    (0, "纸", 1, 24),
    (1, "图"),
    (5, "信", "notice", False, "@我 /开 恢复全部提醒。名牌放在西架。"),
    (6, "信", "badge", True, "名牌放在东架，请带去签到处。"),
    (7, "群", "sign", "@我 开放日工作群请你带上签到表。"),
    (8, "校验"),
    (10, "纸", 2, 3),
    (13, "信", "cloth", True, "请补印一份桌布图样。"),
    (16, "群", "photo", "@我 开放日工作群请你去拍合照。"),
    (17, "纸", 3, 20),
    (18, "纸", 4, 2),
    (19, "信", "bag", True, "请带上备用纸袋。"),
    (22, "群", "return", "@我 开放日工作群请你收回展板。"),
)
SCRIPT = (
    (3, "我在赶稿，先暂停邮件提醒，其他照常"),
    (4, "查设备 相纸"),
    (9, "只查一次来信 名牌"),
    (11, "查来信 名牌"),
    (12, "邮件提醒还开着吗？"),
    (14, "相纸现在还剩多少？"),
    (15, "/停"),
    (20, "/查"),
    (21, "查设备 相纸"),
)


def guide(line):
    print(line, file=sys.stderr, flush=True)


def keyboard():
    # start.py runs isolated (-I), so the unpacked trial is not on sys.path.
    path = Path(__file__).resolve().parent / "letter" / "live_print.py"
    return run_path(str(path))["Keyboard"]()


def run(*, live=False, allow_once=False, capture=False, method="rule_first",
        scene=None, receiver=None, slots=1):
    # A host's synthetic script can never join an authenticated keyboard session.
    if live and (scene is not None or receiver is not None):
        raise ValueError("本人终端不接入外部剧本或接收器")
    keys = keyboard() if live else None
    current = {}

    def grant(key, seq, purpose):
        return current.get(key) == (seq, True) and purpose in ("read", "push")

    box = Mailboxes({"press": grant}, explicit_recipients=True)
    owner, mail, group = MeterOwner(box), box.mailbox("press"), Source(box, "group")
    session = MeterSession(box, {"paper": MeterSpec("相纸", "余量", "张", 100, 5, 60_000)},
                           method=method, slots=slots, track_mail=True, allow_once=allow_once,
                           capture=capture, on_chat_limit="report",
                           receiver=keys.receive if live else receiver)
    paper = session.open("paper")
    beat = 2000 if live else 200
    arrivals = list(FEED) if scene is None else list(scene)
    if scene is None and not live:
        arrivals.extend((at, "本人", line) for at, line in SCRIPT)
    pending = deque(sorted(arrivals, key=lambda row: row[0]))
    turns, proof = 0, None
    with ThreadPoolExecutor(2) as pool:
        consumer = pool.submit(session.run, model=None, max_calls=0)
        try:
            while box.clock() < 50_000 and not consumer.done():
                if proof is not None and proof.done():
                    proof.result()
                    proof = None
                if pending and box.clock() >= pending[0][0] * beat:
                    _, role, *data = pending.popleft()
                    if role == "图":
                        send_image(box, board)  # bundled bitmap and cached OCR only
                        continue
                    if role == "信":
                        key, version, direct, text = data if scene is not None else (data[0], 1, *data[1:])
                        current[key] = (version, direct)
                        mail.post(key, version, text, direct=direct)
                        continue
                    if role == "群":
                        key, version, text = data if scene is not None else (data[0], 1, data[1])
                        group.post(key, version, text)
                        continue
                    if role == "校验":
                        # A slow child must not own the keyboard or dispatch thread.
                        proof = pool.submit(post_check, box, data[0] if scene is not None else False)
                        continue
                    if role == "纸":
                        seq, value = data
                        paper.post(seq, box.clock(), value)
                        continue
                    if role != "本人" or live:
                        raise ValueError("模拟来源不能替本人操作")
                    line, = data
                    if user_turn(line)[0] == "control":
                        guide(f"模拟本人  {line}")
                elif live:
                    line = keys.poll()
                    if line is None:
                        continue
                    if line.strip() == "退出":
                        break
                elif pending:
                    time.sleep(.01)
                    continue
                else:
                    break
                try:
                    owner.post(turns + 1, line)
                    turns += 1
                except ValueError as error:
                    if not live:
                        raise
                    guide(f"未接收。{error}")
        finally:
            # Finish a started check, including its admission, before closing.
            try:
                if proof is not None:
                    proof.result()
            finally:
                box.close()
        summary = consumer.result()
    if pending and not live:
        raise TimeoutError("示范未完整送入")
    return session, summary


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--shift", action="store_true", help="按脚本模拟本人插话")
    mode.add_argument("--shift-live", action="store_true", help="由本人在可信终端插话，不执行脚本提问和设置")
    cli.add_argument("--allow-once", action="store_true", help="允许本人明确要求后单查一封直送来信")
    cli.add_argument("--save", metavar="新目录", help="保存并复核，含全部合成原文和本人输入")
    args = cli.parse_args(argv)
    if args.shift_live and not sys.stdin.isatty():
        cli.error("本人入口只接受键盘。自动演示请用 --shift。")
    if args.save is not None:
        output = Path(args.save)
        if (args.save.replace("\\", "/").startswith("//") or output.exists()
                or not output.parent.is_dir()):
            cli.error("请选择本机已有父目录下的新目录。")
        guide("将保存全部原文和本人输入，含静默邮件。请只用虚构资料。")
    guide(__doc__)
    guide("真实运行随包页数校验。邮件、群聊、相纸读数为合成数据，日历用随包图片的缓存识别结果。无模型。")
    guide("允许本人明确单查，下一问仍按原设置。" if args.allow_once else "单查关闭，启动时加 --allow-once 可开启。")
    if args.shift_live:
        guide("每句回车，50 秒结束，输入 退出 可提前收尾。仅用虚构内容。")
        guide("先输入 暂停邮件提醒，其他照常。约 13 秒后试 只查一次来信 名牌，再问 查来信 名牌。")
        guide("看到相纸不足后（约 22 秒）试 查设备 相纸。用 /停 暂停全部，37 秒后再查相纸。")
        guide("/查 看设置，/开 恢复全部。")
    else:
        guide("脚本先只停邮件，再停全部。看带毫秒数的终端收件，留意单查后的普通追问。")
    session, summary = run(live=args.shift_live, allow_once=args.allow_once,
                           capture=not args.shift_live or bool(args.save))
    guide(f"已接收 {summary['received']} 条输入，含设备接入。终端写出提醒 {summary['alerts']} 次，"
          f"答复 {summary['answers']} 次。未答 {summary['unanswered']} 次。")
    if args.shift:
        first = next(row for row in session.writes if row["kind"] == "answer")
        guide(f"首答写完于 {first['printed_ns'] / 1e6:.1f} 毫秒，末条输入于 {session.events[-1]['at']} 毫秒入队。")
    if args.save:
        digest = save(session, args.save)
        check(args.save, digest)
        guide("本机回放复核通过。另存此摘要用于核对 " + digest)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, TypeError, OverflowError) as error:
        sys.exit(f"未完成。{error}")
