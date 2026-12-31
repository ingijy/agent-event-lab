"""安装本包后运行 python -I -B -X utf8 examples/busy_source.py。

合成船模工坊。真实线程阻塞本地固定函数，不调用模型，不测吞吐。
接收器写入内存即确认。打印顺序按写入排，不能证明人已阅读。
"""
from concurrent.futures import ThreadPoolExecutor
from queue import Empty, Queue
from threading import Event, Lock

from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.session import MailMessage, OwnerInput, Session, Source

TASKS = ("写一句关于落日的短诗。", "请给一幅雪景画取名。")
DECK, MAST = "@我 甲板用栎木 U58。", "@我 桅杆用榉木 V42。"
BUOY, HATCH = "@我 浮标涂橙色 F61。", "@我 舱盖装铜扣 E63。"
GROUP = "@我 请清点木帆 W11。"
MARKS = ("甲板", "栎木", "U58", "桅杆", "榉木", "V42", "浮标", "橙色",
         "F61", "舱盖", "铜扣", "E63", "L93", "D76")


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def trial(slots):
    box = LiveInbox()
    mail, group, owner = Source(box, "inbox"), Source(box, "group"), OwnerInput(box)
    jobs, receipts, release, lock = Queue(), Queue(), Event(), Lock()
    rows, checks = [], []
    busy = 0
    # 故意让有些查询返回整数 1。只有布尔 True 能授权。
    rights = {("deck", 11, "push"): True, ("mast", 17, "read"): True,
              ("buoy", 3, "push"): 1, ("hatch", 7, "push"): True,
              ("deck", 12, "invalidate"): 1, ("hatch", 8, "invalidate"): True}

    def check_mail(key, seq, purpose):
        with lock:
            result = rights.get((key, seq, purpose), False)
            checks.append((key, seq, purpose, repr(result), len(rows)))
            return result

    def receive(note):
        with lock:
            rows.append((note, busy, release.is_set()))
            if note.kind != "chat":  # 本人提问回显也记入行号，不能当答复
                receipts.put((note, len(rows)))
        return True

    def blocked(job):
        nonlocal busy
        with lock:
            busy += 1
        try:
            jobs.put((job, job.messages()))
            require(release.wait(25), "本机固定函数等待放行超时")
            return Reply("固定回答 " + job.events[0].value, finish_reason="stop")
        finally:
            with lock:
                busy -= 1

    def take(queue, what):
        try:
            return queue.get(timeout=5)
        except Empty:
            if task.done():
                task.result()
            raise TimeoutError("未收到" + what) from None

    def expect(kind, text, *decisions):
        nonlocal last
        note, n = take(receipts, text)
        require(note.kind == kind and text in note.text, f"第 {n} 行应有「{text}」，实收 {note}")
        for decision in decisions:
            require(any(c[:4] == decision and last <= c[4] < n for c in checks),
                    f"第 {n} 行前缺少来源核验 {decision}，实有 {checks}")
        last = n
        return note

    def current(note):
        require(isinstance(note, MailMessage) and note.mail_status == "current" and
                note.reference.startswith("R") and note.reference[1:].isdigit(),
                "原文缺少可信编号或状态")
        return note.reference

    app = Session(box, slots=slots, receiver=receive, check_mail=check_mail,
                  window=400, track_mail=True, allow_once=True)
    last = 0
    with ThreadPoolExecutor(1) as runner:
        task = runner.submit(app.run, model=blocked, max_calls=slots)
        try:
            mail.post("deck", 11, DECK)
            first = current(expect("push", DECK, ("deck", 11, "push", "True")))
            for i, question in enumerate(TASKS[:slots], 1):
                owner.post(i, question)
            asked = []
            for _ in range(slots):
                job, messages = take(jobs, "本机回答函数调用")
                require(job.kind == "chat" and not job.cards and not job.context and
                        len(job.events) == 1 and job.events[0].source == "chat" and
                        [m["role"] for m in messages] == ["system", "user"] and
                        messages[1]["content"] == job.events[0].value and
                        not any(s in str(messages) for s in MARKS), "直信混入普通请求或请求结构异常")
                asked.append(job.events[0].value)
            require(sorted(asked) == sorted(TASKS[:slots]), "调用的本人问题不符")
            start = len(rows)
            owner.post(slots+1, "/停")
            expect("control", "规则已生效 · 暂停所有提醒")
            mail.post("mast", 17, MAST)
            owner.post(slots+2, "只查一次来信 桅杆")
            second = current(expect("answer", MAST, ("mast", 17, "read", "True")))
            # 会话没有收到新信。只改变宿主的阅读许可，原问题重问。
            with lock:
                rights["mast", 17, "read"] = 1
            owner.post(slots+3, "只查一次来信 桅杆")
            denied = expect("answer", "未读取正文", ("mast", 17, "read", "1"))
            require("核实" in denied.text and not isinstance(denied, MailMessage) and "R" not in denied.text and
                    not any(s in denied.text for s in MARKS), "拒绝答复附带原文或编号")
            owner.post(slots+4, "查来信 桅杆")
            expect("answer", "未读取正文")
            owner.post(slots+5, "/查")
            expect("answer", "已暂停所有提醒。")
            owner.post(slots+6, "/开")
            expect("control", "规则已生效 · 恢复全部提醒")
            mail.post("buoy", 3, BUOY)
            mail.post("hatch", 7, HATCH)
            third = current(expect("push", HATCH, ("buoy", 3, "push", "1"),
                                   ("hatch", 7, "push", "True")))
            require(len({first, second, third}) == 3, "三件原文编号混用")
            mail.post("deck", 12, "@他人 甲板 L93。")
            mail.post("hatch", 8, "@他人 舱盖 D76。")
            change = expect("push", third, ("deck", 12, "invalidate", "1"),
                            ("hatch", 8, "invalidate", "True"))
            require(isinstance(change, MailMessage) and change.reference == third and
                    change.mail_status == "unavailable" and change.label == "更正" and
                    not any(s in change.text for s in MARKS), "无正文更正异常")
            group.post("sails", 9, GROUP)
            expect("push", GROUP)
            require(all(b == slots and not r for _, b, r in rows[start:last]),
                    "插话期间未占满或已放行")
        finally:
            release.set()
            box.close()
        summary = task.result(timeout=5)

    require(summary["calls"] == slots and summary["visible"] == len(rows) and
            summary["received"] == slots + 13, "调用、写出或输入数不符")
    tail = [n.text for n, _, r in rows[last:] if r and n.label == "只读答复"]
    require(len(rows) == last + slots and sorted(tail) == sorted("固定回答 " + q for q in asked),
            "放行后多发、漏答或提前答复")
    # 每份获准原文只应出现一次，连回显、普通答复和群提醒中夹带的片段也检查。
    extra = "\n".join(n.text for n, _, _ in rows)
    for body in (DECK, MAST, HATCH, GROUP):
        extra = extra.replace(body, "", 1)
    extra = extra.replace("只查一次来信 桅杆", "").replace("查来信 桅杆", "")
    require(not any(s in extra for s in (*MARKS, "@我", "@他人")), "其他行出现额外信件内容")
    for i, (n, count, released) in enumerate(rows, 1):
        print(f"{i:02} {'已放行' if released else f'占用 {count}/{slots}'} {n.label}  {n.text}")
    print(f"通过。{slots} 个回答槽占满时，暂停和恢复均已确认。撤权后复问未重发正文，另件、更正和群提醒已收到。")


if __name__ == "__main__":
    print("合成文字和本机固定函数，不调用模型，不测吞吐。")
    for size in (1, 2):
        trial(size)
