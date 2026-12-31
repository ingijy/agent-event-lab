"""A synthetic dispatch desk. Use --interactive to control both roles locally."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
from pathlib import Path
from queue import Queue, Empty
import sys
from threading import Lock

from eventlab.live import stub
from eventlab.replay import check
from eventlab.session import LiveInbox, MailMessage, OwnerInput, Source, terminal

sys.path.insert(0, str(Path(__file__).resolve().parent))
from personal import Access, PersonalInbox, shown, local_view

KEY = "order"
FIRST = "派车单，请到 3 号口取纸箱。"
NEXT = "派车单，改到 7 号口取纸箱。"
GROUP = "@我 请参加仓库盘点。"


class Desk:
    """One local authority. Revision changes precede publication to the queue."""
    def __init__(self):
        self.lock = Lock()
        self.live = True
        self.seq, self.latest = 0, None

    def issue(self, body):
        if type(body) is not str or not body.strip() or not body.isprintable() or len(body) > 1997:
            raise ValueError("请提供不超过 1997 字的单行虚构正文")
        with self.lock:
            self.seq += 1
            self.latest = body

    def online(self, enabled):
        with self.lock:
            self.live = enabled

    def lookup(self, key):
        with self.lock:
            if not self.live or key != KEY or self.latest is None:
                return None
            return Access(self.seq, read=True, push=True)

    def sync(self, app):
        with self.lock:
            seq, text = self.seq, self.latest
        if text is None:
            raise ValueError("没有可送的合成单据")
        return app.deliver(KEY, seq, direct=True, body=text)


def audit(directory, digest=None):
    """Verify wire receipts first. Then reconstruct only this sample's view."""
    result, stamp = check(directory, digest)
    record = json.loads((directory / "observed.json").read_bytes())
    visible = [shown({k:v for k,v in row.items() if k!="printed_ns"}) for row in record["terminal"]]
    return result, stamp, visible


def demo(out=None):
    desk, box, pending, written = Desk(), LiveInbox(), Queue(), []

    def output(note):
        terminal(note)
        written.append(asdict(note))
        pending.put(note)
        return True

    def expect(kind):
        try:
            note = pending.get(timeout=5)
        except Empty:
            raise RuntimeError("收件超时，请核对本轮输入") from None
        if note.kind != kind:
            raise RuntimeError(f"期望 {kind}，实际为 {note.kind}")
        return note

    def ask(seq,text):
        owner.post(seq, text)
        expect("chat")
        return expect("answer")

    owner, group = OwnerInput(box), Source(box, "group")
    app = PersonalInbox(box, desk.lookup, receiver=output, allow_once=True, capture=out is not None)
    print("合成派车台 · 同一个单号，两个版本。尚未接入真实信箱。", flush=True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(app.run)
        try:
            owner.post(1, "/停")
            expect("control")
            desk.issue(FIRST)
            desk.sync(app)
            desk.issue(NEXT)
            print("派车台改了装货口。信箱仍是旧版，暂不交付旧指令。", flush=True)
            old = ask(2, "只查一次来信 派车单")
            desk.sync(app)
            print("新版来信已到。本人重新查一次。", flush=True)
            current = ask(3, "只查一次来信 派车单")
            plain = ask(4, "查来信 派车单")
            prefs = ask(5, "/查")
            desk.online(False)
            print("派车台离线了。再问同一个问题。", flush=True)
            offline = ask(6, "只查一次来信 派车单")
            owner.post(7, "/开")
            expect("control")
            group.post("stock", 1, GROUP)
            follow = expect("push")
        finally:
            box.close()
        stats = task.result(timeout=5)
    if (any(isinstance(n, MailMessage) or "未读取正文" not in n.text for n in (old, plain, offline))
            or not isinstance(current, MailMessage) or current.mail_status != "current"
            or not current.text.endswith("原文「" + NEXT + "」") or "已暂停" not in prefs.text
            or any("3 号口" in r["text"] for r in written)
            or sum("7 号口" in r["text"] for r in written) != 1
            or follow.text != GROUP or not pending.empty() or stats["calls"]
            or stats["received"] != 10 or stats["alerts"] != 1 or stats["answers"] != 5):
        raise RuntimeError("请核对派车台的实际收件")
    if out is not None:
        stamp = app.save(out)
        replayed, _, view = audit(out, stamp)
        events, info = app.snapshot()
        if stats != replayed or written != local_view(events, info) or [
                {k: v for k, v in row.items() if k not in ("owner_key", "input_seq")}
                for row in written] != view:
            raise RuntimeError("接收器实写和历史回放不一致")
        print("合成采集摘要", stamp)
    print("三次单查，仅新版送达后拿到原文。普通查仍受限，恢复后收到群里盘点。")
    return stats


def interactive(enabled):
    desk, box = Desk(), LiveInbox()
    owner, group = OwnerInput(box), Source(box, "group")
    app = PersonalInbox(box, desk.lookup, allow_once=enabled)
    print("本机合成试用 · 派车台改了装货口，助手只有旧单。现在去哪儿取纸箱？")
    print("终端输入（含管道）都算本人操作。请勿把外部来信直接送进终端。")
    if enabled:
        print("已开启单次查阅。暂停后先同步再查，查完仍暂停。逐行输入，等回执再继续。")
        print("  /停")
        print("  同步")
        print("  只查一次来信 派车单")
        print("  /查")
    else:
        print("默认未开启单次查阅。保持提醒开启，先同步再查。逐行输入，等回执再继续。")
        print("  同步")
        print("  查来信 派车单")
    print("这里只查已同步、能核实且直接发给你的信。信里写着 /开 也不会改设置。")
    print("/查 看设置。/停 长期暂停全部提醒，普通查信也受限。/开 恢复全部提醒。")
    print("试试 改单 改去东二门，再输入 同步，按新正文查，例如 " + ("只查一次来信 东二门" if enabled else "查来信 东二门") + "。")
    print("离线 时无法核实。上线 后如有新单仍需 同步。普通对话用离线替身。")
    print("盘点 模拟群提醒，暂停或重复时可能安静。输入 退出 结束。", flush=True)
    desk.issue(FIRST)
    desk.sync(app)
    desk.issue(NEXT)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(app.run, stub, max_calls=20)
        try:
            for seq,line in enumerate(sys.stdin,1):
                text = line.rstrip("\r\n")
                if text == "退出" or task.done():
                    break
                try:
                    if text.startswith("改单 "):
                        desk.issue(text[3:])
                        print("派车台已改，信箱尚未同步。", flush=True)
                    elif text == "同步":
                        if not desk.live:
                            print("派车台离线，未同步。", flush=True)
                        else:
                            desk.sync(app)
                            print("已把当前版本交给会话。", flush=True)
                    elif text in ("离线", "上线"):
                        desk.online(text == "上线")
                        print("派车台已" + text, flush=True)
                    elif text == "盘点":
                        group.post("stock", seq, GROUP)
                    else:
                        owner.post(seq, text)
                except ValueError as exc:
                    print(str(exc), flush=True)
        finally:
            box.close()
        stats = task.result(timeout=5)
    print("会话输入（含初始来信）", stats["received"], "答复", stats["answers"], "提醒", stats["alerts"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    a = p.add_mutually_exclusive_group()
    a.add_argument("--save", type=Path, help="把合成回放和权限决定存到新的本机目录")
    a.add_argument("--interactive", action="store_true", help="用本人输入替代示范")
    p.add_argument("--allow-once", action="store_true", help="仅在本人终端开启单次查件")
    opts = p.parse_args()
    if opts.allow_once and not opts.interactive:
        p.error("--allow-once 需要 --interactive。自动演示使用固定的合成授权。")
    if opts.interactive:
        interactive(opts.allow_once)
    else:
        demo(opts.save)
