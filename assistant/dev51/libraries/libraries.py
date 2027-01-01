"""同一位读者，两张 12 号预约。所有来信和权限均为虚构。"""
from concurrent.futures import ThreadPoolExecutor
from queue import Queue

from eventlab.model import Reply
from eventlab.session import Mailboxes, MailMessage, OwnerInput, Session


GALAXY = "@我 银河图册到中央馆，书架 A19。"
STARDUST = "@我 星尘索引到沿海馆，书架 B67。"
QUESTION = "馆内代号 M8 指哪种装订？"


def local_answer(job):
    """换问答服务时，只需替换这个函数。"""
    if job.kind != "chat" or job.events[0].value != QUESTION or job.context or job.cards:
        raise ValueError("示例只回答这一个独立问题")
    return Reply("M8 指线装。", finish_reason="stop")


def demo(answer=local_answer):
    print("两家馆都发来 12 号预约。沿海馆改派后，还能查到中央馆那一本吗？")
    # 模拟应用已核实的本地授权。每馆只放行列出的 (馆内号, 版本, 用途)。
    grants = {"central": {("12", 7, "read")}, "coast": {("12", 1, "push")}}
    checks = []

    def check_for(branch):
        def check(key, revision, purpose):
            allowed = (key, revision, purpose) in grants[branch]
            checks.append((branch, key, revision, purpose, allowed))
            return allowed
        return check

    box = Mailboxes({branch: check_for(branch) for branch in grants})
    try:
        box.mailbox("coats")  # 故意拼错，不能借用另一馆的核对函数。
    except ValueError as exc:
        print(f"故意把 coast 拼成 coats，系统拒绝绑定。{exc}")
    else:
        raise RuntimeError("意外接受了未登记的馆名")
    central, coast = box.mailbox("central"), box.mailbox("coast")

    reader, output = OwnerInput(box), Queue()

    def receive(note):
        output.put_nowait(note)
        return True  # 仅确认写入了本地队列。

    def expect(kind, text="", link=None):
        note = output.get(timeout=10)  # 等实际回执，超时只用于报错。
        actual = (note.reference, note.mail_status) if isinstance(note, MailMessage) else None
        if note.kind != kind or text not in note.text or actual != link:
            raise RuntimeError(f"非预期回执：{note}")
        if link not in (("R1", "current"), ("R2", "current")) and any(
                word in note.text for word in ("A19", "B67", "预约已改派", "已换书架")):
            raise RuntimeError("不应写出书架或改派正文")
        print(f"  {note.label}  {note.text}")

    def ask(seq, question, text="", link=None):
        reader.post(seq, question)
        if question in ("/停", "/开"):
            expect("control", text)
        else:
            expect("chat", question)
            expect("answer", text, link)

    session = Session(box, receiver=receive, track_mail=True, allow_once=True)
    with ThreadPoolExecutor(1) as runner:
        running = runner.submit(session.run, answer, max_calls=1)
        try:
            ask(1, "/停", "暂停所有提醒")
            central.post("12", 7, GALAXY)
            ask(2, "只查一次来信 银河", GALAXY, ("R1", "current"))
            ask(3, "查来信 银河", "未读取正文")
            ask(4, QUESTION)
            ask(5, "/开", "恢复全部提醒")

            print("沿海馆也发来 12 号预约，允许推送，未授权回查。")
            coast.post("12", 1, STARDUST)
            expect("push", STARDUST, ("R2", "current"))
            ask(6, "回查来信 R2", "未读取正文")

            print("沿海馆将预约改派给别人。中央馆的原件还能查吗？")
            grants["coast"] = {("12", 2, "invalidate")}
            coast.post("12", 2, "预约已改派。")
            expect("push", "先前原文不能再作为依据", ("R2", "unavailable"))
            ask(7, "回查来信 R1", GALAXY, ("R1", "current"))

            grants["central"] = set()
            central.post("12", 8, "@我 银河图册已换书架。")
        finally:
            box.close()  # 停止收新输入，等会话处理完已接收的内容。
        result = running.result()

    expected = [
        ("central", "12", 7, "read", True),
        ("coast", "12", 1, "push", True),
        ("coast", "12", 1, "read", False),
        ("coast", "12", 2, "invalidate", True),
        ("central", "12", 7, "read", True),
        ("central", "12", 8, "push", False),
    ]
    if checks != expected or not output.empty() or result["conflicts"] or result["calls"] != 1:
        raise RuntimeError(f"请核对两馆的授权和写出记录：{checks} {result}")
    print("两馆核对记录（仅供演示者查看）")
    for branch, key, revision, purpose, allowed in checks:
        print(f"  {branch}  {key}  第{revision}版  {purpose}  {'允许' if allowed else '拒绝'}")
    print("中央馆第 8 版已拒推，接收器没有多收到消息。")


if __name__ == "__main__":
    demo()
