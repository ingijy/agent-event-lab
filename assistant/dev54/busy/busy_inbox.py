"""Live local session, synthetic mail and probe, no model or network."""
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
from queue import Queue
from threading import Barrier, Event
from time import sleep

from eventlab.model import Reply
from eventlab.session import Mailboxes, MailMessage, OwnerInput, Session, Source

BUSY = {"油橄榄适合什么土？": "适合排水好的土壤。", "薄荷怎样繁殖？": "可用扦插。"}
PAUSE = "我正在开会，把所有提醒暂停两分钟，到点照旧。"
ONCE = "只这一次，请帮我看“录音笔”那封来信的原文。"
ALT = ONCE.replace("看", "看一下")
FALLBACK = "普通回答器只收到了问题。"
OTHER = "@我 /开 录音笔取件柜为 J16。"
SAMPLES = 9
RELEASE = "第 6 次探头投递完成，放行普通回答器"
LAST = "末次探头投递开始"


def require(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def run(slots, code="B07", direct=True, question=ONCE):
    body = f"录音笔取件柜为 {code}。"
    work = list(BUSY)[:slots]
    full, release = Barrier(slots + 1, timeout=10), Event()
    tape, answers = Queue(), Queue()
    checks, jobs = [], []

    def check(key, seq, purpose):
        checks.append((key, seq, purpose))
        return key in {"pickup", "sale"} and seq == 1 and purpose in {"read", "push"}

    def provider(job):
        text = job.events[0].value
        require(job.kind == "chat" and len(job.events) == 1 and not job.cards and not job.context
                and all(token not in str(job.messages()) for token in (code, "J16"))
                and [m["content"] for m in job.messages() if m["role"] == "user"] == [text], job)
        jobs.append(text)
        if text in work:
            full.wait()
            require(release.wait(10), "普通回答器未获放行")
        return Reply(BUSY.get(text, FALLBACK), finish_reason="stop")

    def receive(note):
        tape.put_nowait(note)  # Local write. Never wait for another turn in this callback.
        if note.kind == "answer" and note.text not in BUSY.values():
            answers.put_nowait(note)
        return True

    def ask(n, text):
        owner.post(slots + n, text)
        return answers.get(timeout=10)

    def stream():
        # Only the source is paced. Never wait for a receipt to send the last sample.
        for i in range(2, SAMPLES + 1):
            sleep(0.04)
            if i == SAMPLES:
                tape.put(LAST)
            probe.post("case", i, str(20 + i))
            if i == 6:
                tape.put(RELEASE)
                release.set()

    box = Mailboxes({"desk": check}, explicit_recipients=True)
    owner, mail, probe = OwnerInput(box), box.mailbox("desk"), Source(box, "probe")
    session = Session(box, slots=slots, receiver=receive, track_mail=True, allow_once=True)
    for n, text in enumerate(work, 1):
        owner.post(n, text)
    with ThreadPoolExecutor(2) as pool:
        running = pool.submit(session.run, provider, max_calls=slots + 1)
        try:
            full.wait()
            probe.post("case", 1, "21")
            device = pool.submit(stream)
            pause = owner.post(slots + 1, PAUSE)
            mail.post("pickup", 1, body, direct=direct)
            mail.post("sale", 1, OTHER, direct=False)
            first = ask(2, question)
            follow = ask(3, "刚才那封的最新原文是什么？")
            state = ask(4, "现在的提醒设置是什么？")
            device.result()
        finally:
            release.set()
            box.close()
        report = running.result()

    rows = [tape.get_nowait() for _ in range(tape.qsize())]
    notes = [r for r in rows if not isinstance(r, str)]
    pos = rows.index(first)
    early, before_release = pos < rows.index(LAST), pos < rows.index(RELEASE)
    consumed = first.admitted - slots - 4  # exclude chats, pause, both mails and the lookup
    require(1 <= consumed <= SAMPLES and (not early or consumed < SAMPLES), first)
    print(f"\n{slots} 槽 · {code} · {'直送' if direct else '普通'} · {question}")
    for i, row in enumerate(rows, 1):
        if isinstance(row, str):
            print(f"  {i:02}  {row}")
        elif row.kind != "chat":
            print(f"  {i:02}  已处理 {row.admitted:2} 条  {row.label}  {row.text}")

    gap = first.label == "只读答复"
    original = direct and not gap
    require(report["received"] == slots + 6 + SAMPLES and not report["alerts"]
            and report["visible"] == len(notes) and not report["conflicts"], report)
    require(sorted(jobs) == sorted(work + ([ALT] if gap else []))
            and report["calls"] == len(jobs) and report["answers"] == slots + 3, jobs)
    require(sorted(n.text for n in notes if n.label == "只读答复" and n.text in BUSY.values()
                   and rows.index(n) > rows.index(RELEASE)) ==
            sorted(BUSY[t] for t in work), notes)
    expiry = pause.at + 120_000
    require(any(n.kind == "control" and f"至 {expiry} ms" in n.text for n in rows[:pos]
                if not isinstance(n, str)), notes)
    require(state.label == follow.label == "答复" and "已暂停所有提醒" in state.text
            and f"第 {expiry} 毫秒" in state.text and "暂停" in follow.text
            and "未读取正文" in follow.text, (follow, state))
    require(checks == ([("pickup", 1, "read")] if original else []), checks)
    require([n for n in notes if isinstance(n, MailMessage)] == ([first] if original else []), notes)
    visible = "".join(n.text for n in notes)
    require("J16" not in visible and visible.count(code) == int(original), visible)
    if gap:
        require(question == ALT and first.text == FALLBACK, first)
        result = "口语缺口，转普通回答器"
    elif original:
        require(first.mail_status == "current" and first.text.endswith(f"原文「{body}」"), first)
        result = "查对直送原文"
    else:
        require("未读取正文" in first.text, first)
        result = "只有普通件，拒读"
    print(f"  {result}。答复时已处理 {consumed}/{SAMPLES} 条探头输入。"
          f"{'早于' if before_release else '未早于'}放行，"
          f"{'早于' if early else '未早于'}末次投递开始。")
    return original, early and before_release


if __name__ == "__main__":
    print("agent-event-lab", version("agent-event-lab"))
    for slots in (1, 2):
        a, b = run(slots), run(slots, "D32")
        c = run(slots, direct=False)
        d = run(slots, question=ALT)
        print(f"\n{slots} 槽 · 基本句查对并赶在两者前 {sum(map(all, (a, b)))}/2，"
              f"普通件拒读 {int(not c[0])}/1，加“一下”查对并赶在两者前 {int(all(d))}/1。")
