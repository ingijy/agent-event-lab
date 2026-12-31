"""安装支持 allow_once 的版本后运行。仅用虚构来信，会议压缩为一秒。"""
from concurrent.futures import ThreadPoolExecutor
from inspect import signature
from queue import Queue
from time import sleep

from eventlab.session import LiveInbox, OwnerInput, Session, Source, terminal


def demo():
    if "allow_once" not in signature(Session).parameters:
        raise SystemExit("此示例需要支持 allow_once 的安装版本。")
    box, replies, alerts = LiveInbox(), Queue(), []
    owner, mail = OwnerInput(box), Source(box, "inbox")
    tag = "@我 蓝色旅行箱的行李牌放在服务台左边。"
    bus = "@我 接驳车已到，请到雨棚下候车。"

    def show(note):
        if terminal(note) is not True:
            return False
        if note.kind in ("control", "answer"):
            replies.put(note)
        if note.kind == "push":
            alerts.append(note)
        return True

    def ask(seq, text):
        owner.post(seq, text)
        return replies.get(timeout=1)

    print("会议开始。模拟信箱将收到两封信，会议中一封，散会后一封。")
    app = Session(box, receiver=show, allow_once=True, track_mail=True)
    with ThreadPoolExecutor(max_workers=1) as worker:
        done = worker.submit(app.run, None, max_calls=0)
        try:
            end = owner.post(1, "接下来1秒暂停所有提醒").at + 1000
            replies.get(timeout=1)
            first = mail.post("luggage", 1, tag)
            sleep(0.3)  # 给正常提醒留出发送时间。
            print("会议中，先单独查一次，再试普通查询。")
            read = ask(2, "只查一次来信 行李牌")
            denied = ask(3, "查来信 行李牌")
            setting = ask(4, "/查")
            sleep(max(0, end + 80 - box.clock()) / 1000)
            print("会议结束。本人没有再改设置。")
            second = mail.post("shuttle", 1, bus)
        finally:
            box.close()
        result = done.result()

    if not (first.at <= read.at <= denied.at <= setting.at < end <= second.at
            and tag in read.text and "未读取" in denied.text and tag not in denied.text
            and "暂停" in setting.text and str(end) in setting.text
            and len(alerts) == 1 and alerts[0].at >= second.at and bus in alerts[0].text
            and result["calls"] == 0 and result["received"] == 6):
        raise RuntimeError("未核实完整过程，请核对上面的收件内容和时间。")
    print("会中只在主动查阅时看到了行李牌。到期后，接驳车的提醒自动送达。")


if __name__ == "__main__":
    demo()
