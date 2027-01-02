"""实际安装库，两次相同输入，只换提前散会时的说法。"""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

from eventlab.replay import save
from eventlab.session import Mailboxes, OwnerInput, Session, Source, terminal


NORMAL = "只提醒直接提到我的消息"
OLD = "@我 请把折页样张交给叶青。"
NEW = "@我 请到侧台接收灯箱。"
END = "解除临时暂停"


def show(end, output=None, map_sources=False):
    seen, replies = [], Queue()
    # Two accounts, same item number. Only the current local revision in
    # each trusted host view is allowed. No historical body in either check.
    # A host-supplied appendix is optional. The default replay records only
    # session-local keys. Use artificial aliases and artificial item IDs.
    sources, checks = {}, []

    def authorize(account, expected):
        def check(key, seq, use):
            ok = (key, seq, use) == expected
            if map_sources:
                checks.append([account, key, seq, use, ok])
            return ok
        return check

    box = Mailboxes({
        "print": authorize("print", ("16", 4, "read")),
        "stage": authorize("stage", ("16", 1, "push")),
    })
    def deliver(account, local, revision, text):
        event = box.mailbox(account).post(local, revision, text)
        if map_sources:
            sources[event.key] = [account, local]
        return event

    person, room = OwnerInput(box), Source(box, "organizer")

    def receive(note):
        terminal(note)
        seen.append(note)
        if note.kind in ("answer", "control"):
            replies.put(note)
        return True

    def ask(i, command):
        person.post(i, command)
        return replies.get(timeout=5)

    app = Session(box, receiver=receive, capture=output is not None,
                  track_mail=True, allow_once=True)
    with ThreadPoolExecutor(1) as worker:
        task = worker.submit(app.run, None, max_calls=0)
        try:
            ask(1, NORMAL)
            until = person.post(2, "接下来30秒暂停所有提醒").at + 30000
            replies.get(timeout=5)
            deliver("print", "16", 4, OLD)
            read = ask(3, "只查一次来信 折页")
            withheld = ask(4, "查来信 折页")
            check = ask(5, "/查")
            print("提前散会。本人输入", end, flush=True)
            changed = ask(6, end)
            restored = ask(7, "/查")
            print("收到一条北门公告，还有一封来自另一个信箱的点名。", flush=True)
            gate = room.post("gate", 1, "北门")
            later = deliver("stage", "16", 1, NEW)
        finally:
            box.close()
        stats = task.result()
    pushes = [n.text for n in seen if n.kind == "push"]
    expected = ([] if end == END else ["集合地点为北门"]) + ["来信 R2 · " + NEW]
    if not (stats["received"] == 10 and stats["calls"] == 0
            and read.reference == "R1" and OLD in read.text
            and "未读取正文" in withheld.text and sum(OLD in n.text for n in seen) == 1
            and NORMAL in check.text and "已暂停" in check.text and str(until) in check.text
            and check.at <= changed.at <= restored.at <= gate.at <= later.at <= seen[-1].at < until
            and (NORMAL if end == END else "所有提醒类别已开启") in restored.text
            and pushes == expected):
        raise RuntimeError("这次写出与预期不符，请核对实际收件或是否已超过原截止时间")
    if output is not None:
        detail = None
        if map_sources:
            detail = dict(artificial=True, mailboxes=sources, checked=checks)
        print("本场采集摘要", save(app, output, detail=detail))
    return len(pushes)


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--save", type=Path, help="只保存本次合成数据，请指定本机新目录")
    cli.add_argument("--map-sources", action="store_true", help="与 --save 合用，另存合成箱号和本地件号")
    args = cli.parse_args()
    if args.map_sources and not args.save:
        cli.error("--map-sources 需要 --save 和新目录")
    if args.save:
        if str(args.save).replace("\\", "/").startswith("//"):
            cli.error("仅支持本地路径")
        args.save.mkdir(exist_ok=False)
    print("假设平时只收点名。印务和舞台各有一封 16 号来信。下面是两场独立的本机演示。")
    for label, end in (("early", END), ("open", "/开")):
        count = show(end, args.save / label if args.save else None, args.map_sources)
        print("主动提醒", count, "条。到这里本场结束。\n")
    print("两次都查到叶青，后来都赶上了灯箱。用 /开 还会收到北门公告。")


if __name__ == "__main__":
    main()
