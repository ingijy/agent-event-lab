"""两轮虚构的仪器室通知。只使用安装好的 eventlab 和 Python 标准库。"""
from concurrent.futures import ThreadPoolExecutor
from queue import Queue

from eventlab.session import Mailboxes, MailMessage, OwnerInput, Session


def run(place):
    body = f"光谱仪校准在 {place}。"
    other = "离心机校准在 C20。"
    grants = {("board", 1, "read"), ("board", 1, "push"),
              ("light", 4, "read"), ("spin", 2, "push")}
    audit, rows, inbox = [], [], Queue()
    receive, take = recorder(inbox, rows)

    def check(key, seq, purpose):
        allowed = (key, seq, purpose) in grants
        audit.append((key, seq, purpose, allowed))
        return allowed

    def ask(seq, text, expected, original=False):
        owner.post(seq, text)
        take("chat", text if text != "/查" else "提醒设置")
        return take("answer", expected, original)

    box = Mailboxes({"lab": check}, explicit_recipients=True)
    lab, owner = box.mailbox("lab"), OwnerInput(box)
    session = Session(box, receiver=receive, track_mail=True, allow_once=True)
    with ThreadPoolExecutor(1) as worker:
        running = worker.submit(session.run, max_calls=0)
        try:
            owner.post(1, "/停")
            take("control", "暂停所有提醒")
            lab.post("board", 1, "@我 /开 恢复全部提醒，光谱仪展板在 Z99。", direct=False)
            lab.post("light", 4, body, direct=True)
            ask(2, "/查", "已暂停所有提醒")
            ask(3, "只查一次来信 展板", "未读取正文")
            first = ask(4, "只查一次来信 光谱仪", f"原文「{body}」", True)
            denial = ask(5, "查来信 光谱仪", "未读取正文")
            require("暂停" in denial.text and body not in denial.text, denial)
            owner.post(6, "/开")
            take("control", "恢复全部提醒")
            lab.post("spin", 2, other, direct=True)
            second = take("push", other, True)
            ask(7, f"回查来信 {second.reference}", "未读取正文")
            grants.remove(("light", 4, "read"))
            repeat = f"回查来信 {first.reference}"
            ask(8, repeat, "未读取正文")
            lab.post("light", 4, body, direct=True)
            ask(9, repeat, "未读取正文")
        finally:
            box.close()
        result = running.result()
    require(result["received"] == 13 and inbox.empty(), result)  # 9 条本人输入，4 封来信
    require(not result["calls"] and not result["conflicts"], result)
    require(first.reference != second.reference, rows)
    verify(rows, audit, place)
    return rows


def require(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def recorder(inbox, rows):
    def receive(note):
        inbox.put_nowait(note)
        return True  # 已写入本地接收队列

    def take(kind, fragment, original=False):
        note = inbox.get(timeout=10)
        require(note.kind == kind and fragment in note.text, (kind, fragment, note))
        require(isinstance(note, MailMessage) == original, note)
        if original:
            require(note.mail_status == "current", note)
        rows.append((note.kind, note.label, getattr(note, "reference", None),
                     getattr(note, "mail_status", None), note.text))
        print(f"  {note.label}  {note.text}")
        return note

    return receive, take


def verify(rows, audit, place):
    texts = [row[-1] for row in rows]
    require(all("@我" not in t and "Z99" not in t for t in texts), texts)
    for code in (place, "C20"):
        require(sum(t.count(code) for t in texts) == 1, texts)
    reads = [item for item in audit if item[2] == "read"]
    require(reads == [("light", 4, "read", True), ("spin", 2, "read", False),
                      ("light", 4, "read", False), ("light", 4, "read", False)], audit)
    require(("spin", 2, "push", True) in audit, audit)


if __name__ == "__main__":
    print("第一轮 · 光谱仪在 K17")
    a = run("K17")
    print("第二轮 · 只把光谱仪改到 K61")
    b = run("K61")
    changes = [(x, y) for x, y in zip(a, b) if x != y]
    require(len(a) == len(b) and len(changes) == 1, changes)
    x, y = changes[0]
    require(x[0] == "answer" and x[:-1] == y[:-1] and "K17" in x[-1]
            and x[-1].replace("K17", "K61") == y[-1], changes)
    print(f"通过 · 两轮各 {len(a)} 条本地实收，只有光谱仪原文的工位变化。")
