"""Replace the answer function locally. No model service, files or speed measurement."""
from concurrent.futures import ThreadPoolExecutor
from queue import SimpleQueue
from threading import Barrier, Event

from eventlab.ingress import LiveInbox
from eventlab.model import Job, Reply
from eventlab.session import Session, Source

COLOURS = {"M47": "鸢尾紫", "Q52": "浅松绿"}
OPEN, MUTED = "橡木版A83", "未公开丝网D71"


def ink(job: Job) -> Reply:
    """Replace this function with your own answer provider."""
    code = job.events[0].value.split()[1]
    return Reply("使用" + COLOURS[code] + "。", finish_reason="stop")


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def exercise(slots, provider=ink, *, expect_failure=False):
    box = LiveInbox()
    mail = Source(box, "inbox")
    questions = [f"画室色号 {code} 对应哪种油墨？" for code in list(COLOURS)[:slots]]
    full, release, finished = Barrier(slots + 1, timeout=5), Event(), Event()
    fact, paused = Event(), Event()
    jobs, notes = SimpleQueue(), []

    def blocked(job: Job) -> Reply:
        jobs.put(job)
        full.wait()
        try:
            require(release.wait(15), "等待放行超时")
            return provider(job)
        finally:
            finished.set()

    def receive(note):
        require(MUTED not in note.text, "静音正文出现在接收器")
        notes.append(note)
        if note.label == "答复" and "@我 请清点" + OPEN in note.text:
            fact.set()
        if note.label == "答复" and note.text == "已暂停所有提醒。":
            paused.set()
        return True

    session = Session(box, slots=slots, receiver=receive)
    box.post("control", "me", 1, "暂停所有提醒")
    mail.post("private", 1, "@我 " + MUTED)
    box.post("control", "me", 2, "恢复全部提醒")
    mail.post("plate", 1, "@我 请清点" + OPEN)
    for n, question in enumerate(questions, 1):
        box.post("chat", "me", n, question)

    with ThreadPoolExecutor(max_workers=1) as runner:
        running = runner.submit(session.run, blocked, max_calls=slots)
        try:
            full.wait()  # Every worker has entered blocked() and cannot return yet.
            pending = [jobs.get_nowait() for _ in questions]
            for job in pending:
                require(isinstance(job, Job) and job.kind == "chat" and not job.cards and not job.context
                        and len(job.events) == 1 and job.events[0].source == "chat", "非独立对话请求")
                messages = job.messages()
                require([m["content"] for m in messages if m["role"] == "user"] == [job.events[0].value]
                        and not any(s in str(messages) for s in (MUTED, OPEN)), "来信混入普通问题")
            require(sorted(j.events[0].value for j in pending) == sorted(questions), "回调问题不同")
            box.post("chat", "me", slots+1, "上一封来信的原文是什么？")
            require(fact.wait(5), "占满时未查到原文")
            box.post("control", "me", 3, "暂停所有提醒")
            box.post("chat", "me", slots+2, "现在的提醒设置是什么？")
            require(paused.wait(5) and not finished.is_set() and any(
                n.kind == "control" and n.admitted == slots+6 and "暂停所有提醒" in n.text
                for n in notes), "占满时未确认暂停")
        finally:
            release.set()
            box.close()
        try:
            report = running.result(timeout=5)
        except RuntimeError:
            if not expect_failure:
                raise
            report = session.summary()
        else:
            require(not expect_failure, "未报告回答函数失败")

    require(report["received"] == slots+7 and report["calls"] == slots
            and report["visible"] == len(notes), "输入、调用或收件数不符")
    replies = sorted(n.text for n in notes if n.label == "只读答复")
    wanted = [] if expect_failure else sorted("使用"+c+"。" for c in list(COLOURS.values())[:slots])
    require(replies == wanted and report["answers"] == 2+len(wanted)
            and report["by_kind"].get("failure", 0) == int(expect_failure), "回答或失败回执异常")
    print(f"{slots} 个槽全部占用时查到{OPEN}，并确认暂停。放行后" +
          ("收到失败提示，无色号答复。" if expect_failure else " ".join(replies)))
    return report


def unavailable(job: Job) -> Reply:
    raise TimeoutError("模拟回答函数超时")


if __name__ == "__main__":
    exercise(1)
    exercise(2)
    exercise(1, unavailable, expect_failure=True)
    print("会话换模通过")
