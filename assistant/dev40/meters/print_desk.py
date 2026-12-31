"""印刷台的一个班次。所有来信与读数都由本例模拟。"""
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import sleep

from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.mailboxes import Mailboxes
from eventlab.session import Source, terminal


def run(*, east=True, sheets=3, film=8, delivery="前台", receive=terminal, capture=False):
    # 两封原件均可读。直送范围由信箱单独提供，不能从正文猜。
    def check(key, seq, purpose):
        return seq == 1 and key in {"east", "west", "ready"} and purpose in {"read", "push"}

    replies = Queue()

    def write(note):
        if receive(note) is not True:
            return False
        if note.kind in ("control", "answer"):
            replies.put(note)
        return True

    box = Mailboxes({"studio": check}, explicit_recipients=True)
    mail, group = box.mailbox("studio"), Source(box, "group")
    owner = MeterOwner(box)
    desk = MeterSession(box, {
        "paper": MeterSpec("相纸盒", "余量", "张", 100, 5, 60_000),
        "film": MeterSpec("覆膜卷", "余量", "米", 50, 3, 90_000),
    }, receiver=write, allow_once=True, capture=capture)
    paper, roll = desk.open("paper"), desk.open("film")

    last = -1

    def sample(port, seq, value):
        nonlocal last
        while (now := box.clock()) <= last:  # 等本机下一毫秒，不能伪造未来采样。
            sleep(0.001)
        port.post(seq, now, value)
        last = now

    def turn(seq, text):
        owner.post(seq, text)
        if replies.get(timeout=10) is None:  # 消费线程提前结束时，保留原错误。
            worker.result()
            raise RuntimeError("本轮未收到答复或设置回执")

    with ThreadPoolExecutor(1) as pool:
        worker = pool.submit(desk.run, None, max_calls=0)
        worker.add_done_callback(lambda _: replies.put(None))
        try:
            turn(1, "只提醒直接提到我的消息")
            sample(paper, 1, 48)
            sample(roll, 1, 32)
            turn(2, "接下来10分钟，暂停所有提醒")
            a = mail.post("east", 1, "画册试印请用哑光纸。", direct=east)
            b = mail.post("west", 1, "画册试印请用绒面纸。", direct=not east)
            sample(paper, 2, sheets)
            turn(3, "只查一次来信 画册")
            turn(4, "刚才那封有更新吗？")
            turn(5, "相纸盒现在还剩多少？")
            turn(6, "解除临时暂停")
            group.post("tea", 1, "下午茶在休息室。")
            sample(roll, 2, film)
            turn(7, "查设备 覆膜卷")
            sample(roll, 3, 1)  # 新低值无人追问。恢复直送后也不应额外响。
            c = mail.post("ready", 1, f"请把成品交到{delivery}。", direct=True)
        finally:
            box.close()
        worker.result()
    return desk, (a, b, c)


if __name__ == "__main__":
    run()
