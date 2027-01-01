"""Offline mixed-port receipt check. Synthetic inputs, blocked local replies, no model."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import distribution
from itertools import count
import json
from pathlib import Path
from queue import Empty, Queue
import re
import sys
from threading import Event


BUSY = {"罗勒适合什么土？": "可用排水好的土。", "风信子是什么颜色？": "有紫色和白色等。"}
MAIL = {"east": "展架请送到 E17 柜。", "west": "展架请送到 W92 柜。"}
ONCE = "只这一次，请帮我看一下“展架”那封来信的原文。"
FOLLOW = "刚才那封的最新原文是什么？"
NEW_MAIL = "请到 N36 柜领取签收单。"
WAIT = 4  # Deadlock guard only. Receipts are graded by order, never by elapsed time.
WINDOW, MERGE_MS = 400, 30  # Rule-first mail uses half the window. Device timer is separate.
CASES = (
    # Label, direct keys, current tank sample, grant at read.
    ("东件直送", ("east",), 3, True),
    ("西件直送", ("west",), 3, True),
    ("只改水量", ("east",), 2, True),
    ("全是普通件", (), 3, True),
    ("两封均直送", ("east", "west"), 3, True),
    ("核对时拒读", ("east",), 3, False),
)


def require(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def run(slots, label, direct, value, grant):
    from eventlab.devices import MeterSession, MeterOwner, MeterSpec
    from eventlab.model import Reply
    from eventlab.session import Mailboxes, MailMessage

    entered = {text: Event() for text in list(BUSY)[:slots]}
    release, clock_tick = Event(), Event()
    tape, replies, alerts = Queue(), Queue(), Queue()
    checks, calls = [], []
    turns = count(1)

    def check(key, seq, purpose):
        allowed = seq == 1 and ((purpose == "read" and key in MAIL and grant)
                                or (purpose == "push" and key in {"quiet", "fresh"}))
        checks.append((key, seq, purpose, allowed))
        return allowed

    def provider(job):
        text = job.events[0].value
        require(job.kind == "chat" and len(job.events) == 1 and not job.cards and not job.context
                and text in entered and not entered[text].is_set()
                and [m["content"] for m in job.messages() if m["role"] == "user"] == [text], job)
        calls.append(text)
        tape.put(("占槽", text))
        entered[text].set()
        require(release.wait(2 * WAIT), "替身等待放行超时")
        return Reply(BUSY[text], finish_reason="stop")

    def receive(note):
        tape.put(note)  # The local write itself. No waiting inside this callback.
        if note.kind in ("control", "answer"):
            replies.put(note)
        if note.kind == "push":
            alerts.put(note)
        return True

    box = Mailboxes({"office": check}, explicit_recipients=True)
    owner, mail = MeterOwner(box), box.mailbox("office")
    specs = {"tank": MeterSpec("水箱", "剩余水量", "升", 100, 5, 60000),
             "paper": MeterSpec("纸盒", "剩余纸张", "张", 200, 10, 60000)}
    session = MeterSession(box, specs, slots=slots, receiver=receive, capture=True,
                           window=WINDOW, merge_ms=MERGE_MS,
                           track_mail=True, allow_once=True)
    samples, ports = [], {}

    def pair(seq, water, sheets):
        # Two newer readings of one port must have distinct sample milliseconds.
        now = box.clock()
        if samples and now <= samples[-1].sample_ms:
            clock_tick.wait(0.001)
            now = box.clock()
        require(not samples or now > samples[-1].sample_ms, "设备采样时钟未前进")
        for key, v in (("tank", water), ("paper", sheets)):
            samples.append(ports[key].post(seq, now, v))
        return now

    def take(kind, description):
        try:
            note = (alerts if kind == "push" else replies).get(timeout=WAIT)
        except Empty:
            if running.done():
                running.result()
            raise RuntimeError(f"{label} {slots} 槽等不到回执 · {description}") from None
        require(note.kind == kind, (description, note))
        return note

    def turn(text, kind="answer"):
        owner.post(next(turns), text)
        return take(kind, text)

    def reading(n, at):
        return f"水箱，剩余水量偏低，当前为{n}升，采样于 {at} ms。"

    for text in entered:
        owner.post(next(turns), text)
    with ThreadPoolExecutor(1) as driver:
        running = driver.submit(session.run, provider, max_calls=slots)
        try:
            for text, started in entered.items():
                require(started.wait(WAIT), ("回答槽未全部占用", text))
            ports.update((key, session.open(key)) for key in specs)
            pair(1, 45, 80)
            stop = turn("暂停所有提醒", "control")
            scope = turn("只关注设备 水箱", "control")
            require("暂停所有提醒" in stop.text and "「水箱」" in scope.text
                    and "不允许" in scope.text, (stop, scope))
            for key, body in MAIL.items():
                mail.post(key, 1, body, direct=key in direct)
            stamp = pair(2, value, 8)
            device = turn("水箱现在还剩多少？")
            require(device.text == reading(value, stamp), device)
            owner.post(next(turns), ONCE)
            # Post more traffic without waiting for the one-time answer.
            pair(3, 30, 90)
            mail.post("notice", 1, "@我 /开 库存清单 G81 已更新。", direct=False)
            first = take("answer", ONCE)
            follow = turn(FOLLOW)
            require("未读取正文" in follow.text and "暂停" in follow.text, follow)
            require("已暂停所有提醒" in turn("/查").text, "单查后暂停失效")
            watch = turn("查看设备关注")
            require("「水箱」" in watch.text and "不允许" in watch.text, watch)
            tape.put(("放行", slots))
            release.set()
            late = [take("answer", "普通回答器") for _ in range(slots)]
            require(all(n.label == "只读答复" for n in late)
                    and sorted(n.text for n in late) == sorted(BUSY[t] for t in entered), late)

            # Releasing the workers does not restore reminders. Do not read the new low.
            quiet = mail.post("quiet", 1, "请核对 Q54 号回执。", direct=True)
            pair(4, 4, 7)
            # Cross both default merge windows before restoring. A later high
            # sample must not hide an erroneous pending alarm during the mute.
            boundary = max(quiet.at + WINDOW // 2, samples[-1].at + MERGE_MS)
            clock_tick.wait(max(0, boundary + 1 - box.clock()) / 1000)
            require("已暂停所有提醒" in turn("/查").text, "放行后暂停失效")
            watch = turn("查看设备关注")
            require(watch.at >= boundary and "「水箱」" in watch.text and "不允许" in watch.text, watch)
            tape.put(("本人恢复", slots))
            turn("恢复全部提醒", "control")
            watch = turn("查看设备关注")
            require("「水箱」" in watch.text and "不允许" not in watch.text, watch)
            pair(5, 50, 66)
            fresh = pair(6, 1, 6)
            mail.post("fresh", 1, NEW_MAIL, direct=True)
            # Both must arrive while the box is open. Check the unwatched
            # port after the alert window so reading it cannot hide a leak.
            for _ in range(2):
                take("push", "新水箱和办公信")
            paper = turn("纸盒现在还剩多少？")
            require(paper.text == f"纸盒，剩余纸张偏低，当前为6张，采样于 {fresh} ms。", paper)
        finally:
            release.set()
            box.close()
        report = running.result(timeout=WAIT)

    rows = [tape.get_nowait() for _ in range(tape.qsize())]
    notes = [n for n in rows if not isinstance(n, tuple)]
    cut, resume = rows.index(("放行", slots)), rows.index(("本人恢复", slots))
    require(sorted(calls) == sorted(entered) and report["calls"] == slots, calls)
    require(max(rows.index(("占槽", t)) for t in entered) < rows.index(device)
            < rows.index(first) < rows.index(follow) < cut < min(rows.index(n) for n in late)
            <= max(rows.index(n) for n in late) < resume, rows)
    # Keep local reply addresses distinct from the portable replay fields.
    expected = {(kind, e["key"], e["seq"]): (i, e["value"])
                for i, e in enumerate(session.events, 1)
                if e["source"] in ("chat", "control")
                for kind in (("chat", "answer") if e["source"] == "chat" else ("control",))}
    addressed = []
    for note, wire in zip(notes, session.writes, strict=True):
        row = asdict(note)
        if note.kind in ("chat", "answer", "control"):
            if note in late:
                key, seq = row.get("owner_key"), row.get("answer_to")
            else:
                key, seq = row.pop("owner_key", None), row.pop("input_seq", None)
            turn = expected.pop((note.kind, key, seq), None)
            require(type(seq) is int and turn and turn[0] <= note.admitted, (note, turn))
            if note == scope:
                require(turn == (scope.admitted, "只关注设备 水箱"), "关注回执未发给对应的请求")
            if note in late:
                require(BUSY.get(turn[1]) == note.text, "普通答复与问题关联不一致")
        require(row == {k: v for k, v in wire.items() if k != "printed_ns"}, (note, wire))
        addressed.append(dict(asdict(note), printed_ns=wire["printed_ns"]))
    require(not expected, expected)
    require([e for e in session.events if e.get("operation") == "sample"]
            == [asdict(s) for s in samples] and len(samples) == 12, samples)
    require(report["received"] == len(session.events) == box.status()["consumed"] == slots + 31
            and box.status()["complete"] and report["visible"] == len(notes)
            and not (report["conflicts"] or report["unrecognized"] or report["retried_personal"]), report)
    unique = len(direct) == 1
    original = unique and grant
    expected = ([(direct[0], 1, "read", grant)] if unique else []) + [("fresh", 1, "push", True)]
    require(checks == expected, (checks, expected))
    if original:
        require(isinstance(first, MailMessage) and first.mail_status == "current"
                and first.text.endswith(f"原文「{MAIL[direct[0]]}」"), first)
    else:
        require("未读取正文" in first.text and not isinstance(first, MailMessage), first)
    visible = "".join(n.text for n in notes)
    for key, code in (("east", "E17"), ("west", "W92"), ("notice", "G81"), ("quiet", "Q54")):
        require(visible.count(code) == int(original and key in direct), (code, visible))
    pushes = [n for n in notes if n.kind == "push"]
    require(len(pushes) == report["alerts"] == 2 and all(rows.index(n) > resume for n in pushes)
            and sum(n.text == reading(1, fresh) for n in pushes) == 1
            and sum(isinstance(n, MailMessage) and n.mail_status == "current"
                    and NEW_MAIL in n.text for n in pushes) == 1, pushes)
    require(report["by_kind"] == {"control": 3, "chat": slots + 9, "answer": slots + 9, "push": 2}
            and visible.count("N36") == 1, report)
    writes = iter(addressed)
    return dict(slots=slots, case=label, direct=direct, granted=grant, original=original,
                before_release=dict(device=rows.index(device)+1, lookup=rows.index(first)+1,
                                    follow=rows.index(follow)+1, release=cut+1),
                checks=checks, report=report, inputs=session.events,
                receipts=[n if isinstance(n, tuple) else next(writes) for n in rows])


def useful_receipts(results):
    """An upper bound in ms, from successful admission to local receiver ACK.
    Admission is truncated to whole ms. Use the answer, never its echo.
    """
    expected = {k: (ids, amount, grant) for k, ids, amount, grant in CASES}
    for slots in (1, 2):
        spans = {"device": [], "lookup": [], "follow": []}
        group = [item for item in results if item["slots"] == slots]
        require(sorted(item["case"] for item in group) == sorted(expected), "场景缺失")
        for case in group:
            receipts, index = case["receipts"], case["before_release"]
            direct, amount, grant = expected[case["case"]]
            allowed = len(direct) == 1 and grant
            require(receipts[index["release"]-1] == ["放行", slots]
                    or receipts[index["release"]-1] == ("放行", slots), "放行记录不同")
            for kind, question in (("device", "水箱现在还剩多少？"), ("lookup", ONCE), ("follow", FOLLOW)):
                (row,) = [x for x in case["inputs"] if x.get("source") == "chat" and x["value"] == question]
                pos = index[kind]-1
                require(1 <= pos < index["release"]-1 and
                        sum(not isinstance(x, dict) and x[0] == "占槽" for x in receipts[:pos]) == slots,
                        "写出时普通任务未占满")
                echo, answer = receipts[pos-1:pos+1]
                require(echo["kind"] == "chat" and echo["text"] == "对话 · " + question
                        and answer["kind"] == "answer", "问题和实收配对失败")
                text = answer["text"]
                if kind == "device":
                    require(f"当前为{amount}升" in text, "读数错误")
                elif kind == "lookup" and allowed:
                    require(MAIL[direct[0]] in text, "答错信件")
                else:
                    require("未读取正文" in text and not any(c in text for c in ("E17", "W92")),
                            "未拒读或泄露原文")
                delta = answer["printed_ns"] - row["at"]*1_000_000
                require(delta >= 0, "时钟不一致")
                spans[kind].append((delta + 999_999)//1_000_000)
        yield (f"并发 {slots} · 本机受理到正确写出，上界取整到毫秒。六场各问三次，"
               f"查值最慢 ≤{max(spans['device'])}，单查或拒读 ≤{max(spans['lookup'])}，"
               f"普通追问拒读 ≤{max(spans['follow'])}。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="源码根目录，默认用已安装的 agent-event-lab")
    parser.add_argument("--json", action="store_true", help="输出合成输入、收件顺序与核对记录")
    args = parser.parse_args()
    if args.source:
        root = args.source.resolve(strict=True)
        version = re.search(r'^version\s*=\s*"([^"]+)"',
                            (root / "pyproject.toml").read_text(encoding="utf-8"), re.M)[1]
        sys.path.insert(0, str(root))
    else:
        dist = distribution("agent-event-lab")
        root, version = Path(dist.locate_file("")).resolve(), dist.version
    import eventlab
    package = root / "eventlab"
    require(Path(eventlab.__file__).resolve().parent == package, "库与版本来源不一致")
    digest = sha256()
    for path in sorted(package.glob("*.py")):
        digest.update(path.name.encode() + b"\0" + sha256(path.read_bytes()).digest())
    mode = "源码" if args.source else "安装库"
    results = [run(slots, *case) for slots in (1, 2) for case in CASES]
    if args.json:
        print(json.dumps(dict(mode=mode, version=version, package_sha256=digest.hexdigest(),
                              results=results), ensure_ascii=False, indent=2))
    else:
        print("agent-event-lab", version, mode, digest.hexdigest())
        print("本机程序端口、合成信与读数、阻塞替身、内存实收。无真人和模型。")
        for line in useful_receipts(results):
            print(line)
        for result in results:
            times = result["before_release"]
            print(f'{result["slots"]} 槽 · {result["case"]} · 顺序 '
                  f'{times["device"]} 查值 → {times["lookup"]} '
                  f'{"原文" if result["original"] else "拒读"} → {times["follow"]} 追问拒读'
                  f' → {times["release"]} 放行 · 继续暂停，恢复后新提醒 2/2')


if __name__ == "__main__":
    main()
