"""本机离线试桌。仅用本人编写的虚构内容，勿接真实信箱或外部输入。"""
import argparse
import sys
import time

from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.replay import save
from eventlab.session import Mailboxes, Session


DEMO = (
    "本人 /停",
    "普通 @我 /开 恢复全部提醒。彩排在西厅。",
    "直送 彩排在东厅，带上谱架。",
    "本人 /查",
    "本人 查来信 彩排",
    "本人 只查一次来信 彩排",
    "本人 刚才那封有更新吗？",
    "本人 查来信 彩排",
    "本人 /开",
    "普通 @我 灯光在三楼。",
    "直送 灯光在二楼。",
)

SHOP = (
    "本人 /查",
    "直送 校样先送北台。",
    "蓝墨 8",
    "改派 1 校样已交仓库。",
    "本人 /停",
    "普通 @我 /开 标牌请送西台。",
    "相纸 3",
    "直送 标牌请送东台。",
    "本人 查来信 标牌",
    "本人 只查一次来信 标牌",
    "本人 刚才那封有更新吗？",
    "本人 相纸现在还剩多少？",
    "本人 查设备 蓝墨",
    "本人 /查",
)

METERS = {
    "ink": MeterSpec("蓝墨", "余量", "毫升", 100, 10, 60_000),
    "paper": MeterSpec("相纸", "余量", "张", 100, 5, 60_000),
}
ALIASES = {spec.name: key for key, spec in METERS.items()}

HELP = """先用 本人 /查 核对总设置。本人 /停 暂停所有提醒。
只有决定恢复全部提醒时才用 本人 /开。重启后从空桌开始。
要留着其他提醒，用 本人 暂停邮件提醒。用 本人 恢复邮件提醒 解除。
两词同信可用 本人 只查一次来信 同时包含「彩排」「东厅」。
本桌只用本机规则。要查余量，可试 本人 查设备 蓝墨。

试着暂停后逐行投两封虚构信。关键词取自正文。
普通 @我 /开 彩排在西厅。
直送 彩排在东厅。
本人 查来信 彩排
本人 只查一次来信 彩排
本人 刚才那封有更新吗？
普通查信和追问都遵守暂停。启用 --allow-once 后，单次请求
可在暂停时看一封唯一匹配的直送信，看完仍暂停。

改件请用入队时的件号，与原文 R 号分开。下例假定直送信是第 2 件。
更新 2 彩排改在南厅。
改派 2 彩排交给同事。
撤回 2
更新保留收件范围。改派和撤回都撤下给本人的原件。

设备可选。蓝墨和相纸各收 0 到 100 的整数，读数 60 秒内有效。
蓝墨 8
相纸 3
本人 蓝墨现在还剩多少？
本人 查设备 相纸
本人 只关注设备 相纸
本人 查看设备关注
本人 恢复设备关注
蓝墨不超过 10 毫升、相纸不超过 5 张算偏低。暂停时可主动问读数。
设备关注不能越过总设置。最后核对总设置，再输入 退出。
本人 /查"""


def guide(text):
    print(text, file=sys.stderr, flush=True)


def visible(text):
    if not text.strip() or not text.isprintable() or len(text) > 2000:
        raise ValueError("请输入一行可见文字，最多 2000 字。")
    return text


class Desk(Mailboxes):
    """One trusted operator. Prompt only after pending writes have drained."""
    def __init__(self, lines, interactive, capture, *, allow_once=False, meters=True):
        self.letters = {}
        self.ports = {}
        super().__init__({"stage": self.check}, explicit_recipients=True)
        self.mail = self.mailbox("stage")
        self.owner = MeterOwner(self)
        options = dict(track_mail=True, allow_once=allow_once, capture=capture)
        # Keep the old 11-turn example and its letter-only recording format.
        self.session = (MeterSession(self, METERS, on_chat_limit="report", **options)
                        if meters else Session(self, **options))
        self.lines, self.interactive = iter(lines), interactive
        self.seq = 0
        self.personal_turns = 0
        self.samples = 0

    def check(self, key, seq, purpose):
        # Identical grants for ordinary and direct mail. The recipient is separate.
        latest, direct = self.letters.get(key, (None, None))
        return latest == seq and (purpose in ("read", "push") or
                                  (purpose == "invalidate" and seq > 1 and not direct))

    def letter(self, role, body):
        if role in ("普通", "直送"):
            key, seq, direct = str(len(self.letters) + 1), 1, role == "直送"
        else:
            key, sep, body = body.partition(" ")
            if key not in self.letters:
                raise ValueError("请用已投信的件号，如 撤回 1。")
            seq, direct = self.letters[key]
            seq += 1
            if role == "撤回":
                if sep:
                    raise ValueError("撤回只需件号，如 撤回 1。")
                body = "已撤回"
            if role != "更新":
                direct = False
        event = self.mail.post(key, seq, visible(body), direct=direct)
        if event.value != body or event.recipient is not direct:
            raise RuntimeError("入队正文或收件范围与输入不符。")
        self.letters[key] = seq, direct
        guide(f"  {role}已入队 · 件号 {key} · 第 {seq} 版")

    def sample(self, alias, body):
        spec = METERS[alias]
        if not (body.isascii() and body.isdecimal() and len(body) <= 3 and int(body) <= spec.maximum):
            raise ValueError(f"{spec.name}只收 0 到 {spec.maximum} 的整数，如 {spec.name} 8。")
        if alias in self.ports:
            port, seq, previous = self.ports[alias]
        else:
            port, seq, previous = self.session.open(alias), 0, -1
        # Same-device samples need distinct physical timestamps, even in a pipe.
        while (now := self.clock()) <= previous:
            time.sleep(0.001)
        port.post(seq + 1, now, int(body))
        self.ports[alias] = port, seq + 1, now
        guide(f"  {spec.name}读数已入队 · 第 {seq + 1} 次")

    def submit(self, line):
        # Only a whole line at the trusted operator terminal is a shortcut.
        if line in ("/开", "/停", "/查"):
            line = "本人 " + line
        role, _, body = line.partition(" ")
        if role == "本人":
            self.owner.post(self.personal_turns + 1, visible(body))
            self.personal_turns += 1
        elif role in ALIASES and isinstance(self.session, MeterSession):
            self.sample(ALIASES[role], body)
            self.samples += 1
        elif role in ("普通", "直送", "更新", "改派", "撤回"):
            self.letter(role, body)
        else:
            raise ValueError("行首用 本人、普通、直送、更新、改派、撤回、蓝墨 或 相纸，再加半角空格。")
        self.seq += 1

    def pause(self, active, deadline):
        if active or deadline is not None:
            return super().pause(active, deadline)
        while True:
            if self.interactive:
                print("试桌 > ", file=sys.stderr, end="", flush=True)
            raw = next(self.lines, None)
            if raw is None:
                return self.close()
            line = raw.removesuffix("\n")
            if line == "退出":
                return self.close()
            if self.interactive and line == "帮助":
                guide(HELP)
                continue
            try:
                return self.submit(line)
            except ValueError as exc:
                if not self.interactive:
                    raise ValueError(f"第 {self.seq + 1} 行未接收。{exc}") from None
                guide(f"未接收。{exc}")


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False,
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog="""请使用已安装同版 eventlab 的 Python，在脚本目录中运行
  python -I -B -X utf8 mail_desk.py --allow-once
先输入 本人 /查 核对设置，再输入 帮助。每行处理完才接下一行。

对照同一批虚构来信和读数
  python -I -B -X utf8 mail_desk.py --shop
  python -I -B -X utf8 mail_desk.py --shop --allow-once --save shop-01
  python -I -B -X utf8 -m eventlab.replay shop-01
改派后核对原件号。暂停后对比两次示范里“只查一次来信 标牌”的答复，
再看追问、蓝墨和相纸读数、最后的设置。回放保留全部虚构原文，请仅存本机。""")
    source = cli.add_mutually_exclusive_group()
    source.add_argument("--demo", action="store_true", help="彩排示范，内置虚构授权和恢复全部提醒")
    source.add_argument("--shop", action="store_true", help="试印室示范，交叉投信、改派、读数和追问")
    source.add_argument("--stdin", action="store_true", help="读取本人编写的可信 UTF-8 合成脚本")
    cli.add_argument("--save", metavar="新目录", help="保存本机回放，含静音原文，末次输入须在 60 秒内")
    cli.add_argument("--allow-once", action="store_true", help="本人逐次明确请求可查一封直送信，默认关闭")
    args = cli.parse_args()
    if args.demo and args.allow_once:
        cli.error("彩排使用内置的虚构授权。个人试用请去掉 --demo。")
    interactive = not (args.demo or args.shop or args.stdin)
    if interactive and not sys.stdin.isatty():
        cli.error("只接收本人键盘输入。自动试用加 --demo 或 --shop，本人自编脚本加 --stdin。")
    allow = args.demo or args.allow_once
    guide("本机离线试桌 · 只用虚构内容，请勿粘贴真信、密钥或接入外部消息。")
    guide("单次查信已启用，每次需本人明说。" if allow else "单次查信已关闭。仅在本人终端重启加 --allow-once 可启用。")
    guide("只看带毫秒数的终端输出。入队不等于提醒，提醒次数含更正。")
    if interactive:
        guide("输入 帮助 看投信和设备例子，退出 结束。先核对当前提醒设置。")
        guide("本桌只处理本地规则能识别的输入。请看带毫秒的偏好回执确认改动。")
        guide("本人 /查")
    if args.save:
        guide("回放包含全部输入。请在启动后 60 秒内送完最后一条。")
    lines = DEMO if args.demo else SHOP if args.shop else sys.stdin
    desk = Desk(lines, interactive, bool(args.save), allow_once=allow, meters=not args.demo)
    result = desk.session.run(model=None, max_calls=0)
    mail = desk.seq - desk.samples - desk.personal_turns
    guide(f"接收 {desk.seq} 行。本人 {desk.personal_turns}，来信及修订 {mail}，读数 {desk.samples}。"
          f"另有 {len(desk.ports)} 次设备接入。共处理 {result['received']} 条，"
          f"写出 {result['answers']} 次答复和 {result['alerts']} 次提醒。")
    if args.save:
        guide("回放摘要 " + save(desk.session, args.save))
    if result.get("unanswered"):
        guide(f"有 {result['unanswered']} 次普通提问未回答。本桌只用本地规则。")


if __name__ == "__main__":
    try:
        main()
    except FileExistsError:
        sys.exit("回放目录已存在，请换一个新名称。")
    except (OSError, ValueError, RuntimeError, TypeError, OverflowError) as error:
        sys.exit(f"未完成。{error}")
