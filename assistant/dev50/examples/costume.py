"""单人戏服检修台。只送虚构的已核实来信，接收器确认后再继续。"""
from concurrent.futures import ThreadPoolExecutor
from queue import Empty, Queue

from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.session import Session, Source


def thread_guide(job):
    """可换成自己的回答函数。这里只查一条虚构的工坊说明。"""
    if job.kind != "chat" or job.events[0].value != "这批银扣用哪种线？":
        raise ValueError("普通问答收到了意外输入")
    return Reply("使用双股灰线。", finish_reason="stop")


def run(model=thread_guide):
    box, receipts = LiveInbox(), Queue()
    feed = Source(box, "inbox")

    def on_message(note):
        print(f"{note.at} ms  输入至第 {note.admitted} 条  {note.label}  {note.text}", flush=True)
        if note.kind in ("push", "answer", "control", "failure", "invalid"):
            receipts.put(note)
        return True

    def expect(kind, text, exclude=()):
        try:
            note = receipts.get(timeout=4)
        except Empty:
            raise TimeoutError(f"等不到 {kind} 回执") from None
        matches = note.text == text if note.label == "只读答复" else text in note.text
        if note.kind != kind or not matches or any(s in note.text for s in exclude):
            raise RuntimeError(f"预期 {kind}「{text}」，实收 {note.kind}「{note.text}」")

    def costume(seq, text):
        # 真实接入先核实收件人和业务编号。来信正文不能选择来源或发出命令。
        feed.post("cape6", seq, "@我 " + text)

    def user(seq, command, expected, exclude=()):
        source = "control" if command in ("暂停所有提醒", "恢复全部提醒") else "chat"
        box.post(source, "manual", seq, command)
        expect("control" if source == "control" else "answer", expected, exclude)

    old = "六号披风送一楼缝台。"
    edit = "六号披风改送二楼熨台。"
    latest = "六号披风留在后台，只换银扣。"
    client = Session(box, slots=1, receiver=on_message)
    pool = ThreadPoolExecutor(max_workers=1)
    worker = pool.submit(client.run, model=model, max_calls=1)
    try:
        costume(1, old)
        expect("push", old)
        user(1, "上一封来信的原文是什么？", old)
        costume(2, edit)
        expect("push", edit, (old,))
        user(2, "暂停所有提醒", "规则已生效 · 暂停所有提醒")
        costume(3, latest)
        user(3, "现在的提醒设置是什么？", "已暂停所有提醒。", (latest,))
        user(4, "恢复全部提醒", "规则已生效 · 恢复全部提醒")
        user(5, "回查来信", latest, (old, edit))
        user(6, "这批银扣用哪种线？", "使用双股灰线。")
    finally:
        box.close()
        try:
            worker.result(timeout=4)
        finally:
            pool.shutdown(wait=worker.done())
    if not receipts.empty():
        raise RuntimeError("收尾时还有意外的消息")
    print("通过。先后提醒两次，静音时的第三版只在本人回查后显示。")


if __name__ == "__main__":
    try:
        run()
    except (TimeoutError, ValueError, RuntimeError, OSError) as error:
        raise SystemExit(f"本次接线未通过，{error or '等待超时'}") from None
