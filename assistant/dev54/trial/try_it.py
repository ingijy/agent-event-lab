"""One local shift. Data cannot select a command, a model or an owner turn."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from email.message import EmailMessage
from email.policy import SMTP
from hashlib import sha256
from importlib.metadata import distribution
from importlib.util import find_spec
from io import BytesIO
import json
from math import isqrt
from pathlib import Path
import re
import struct
import subprocess
import sys
from threading import Event, Lock
import wave

HERE = Path(__file__).resolve().parent
SCENE = "0715c1ab7c4fbebc5682dcdfa40f2280b7943ddf3d848f11ab2fcf96adbba0ed"
BEACON = "bb3c32da30e169433c876b1cde3870fa1a2ac8db6e04f5e47406baea50d3578e"
OUTPUT = Lock()
CHILD = """expected = {'cover', 'roster', 'appendix'}
received = {'cover', 'roster'}
print(len(received), len(expected))
raise SystemExit(0 if received == expected else 7)
"""
# The demo and the keyboard both use MeterOwner.post. Never accept these
# commands from a file or from the material being read.
DEMO = (
    (300, "暂停邮件提醒", "暂停"),
    (400, "导览台的信标强度低于63格时提醒我", "62 *格"),
    (690, "查看导览台的个人预警", "62 *格"),
    (1100, "查设备 导览台", "61 *格"),
    (1500, "请把导览台的预警设为50格", "50 *格"),
    (3100, "导览台信标强度不超过60格就提醒我", "60 *格"),
    (3480, "恢复邮件提醒", "开启|已开|恢复|已打开"),
    (4220, "取消导览台的个人预警", "撤销|取消"),
    (4360, "查看导览台的个人预警", "未设置"),
)


CHECK_ONCE = (
    (300, "暂停邮件提醒"),
    (815, "只查一次来信 访客卡"),
    (1100, "恢复邮件提醒"),
    (1840, "只查一次来信 托盘"),
    (2700, "查来信 访客卡"),
)


# One MeterOwner. The second turn is legal only after the first terminal write.
LIMIT = "导览台的个人预警为「信标强度不超过 62 格时提醒」"
CLARIFY = (
    (300, "请在低于六十三格时提醒我", ("设置未变", "还缺设备名", "设备是", "45 秒")),
    (1480, "设备是导览台", (LIMIT, "只看后续新样本", "原告警规则不变")),
    (1945, "查看导览台的个人预警", (LIMIT,)),
    (4150, "取消导览台的个人预警", ("已撤销导览台的个人预警", "原告警规则不变")),
    (4320, "查看导览台的个人预警", ("导览台的个人预警为「未设置」",)),
)


@dataclass
class Lookup:
    origin: tuple[str, int]
    word: object
    acknowledged: bool = False
    checked: tuple[str, int] | None = None


def say(line):
    with OUTPUT:
        print(line, flush=True)


def checked(name, digest):
    path = HERE / name
    if not path.is_file() or path.resolve() != path or path.stat().st_size > 262144:
        raise ValueError(f"请核对随附的 {name} 文件。")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"{name} 已变化，请使用随附原件。")
    return raw


def decode_beacon(raw):
    # Two 200 ms RMS windows per sample. Use the stronger half.
    with wave.open(BytesIO(raw), "rb") as audio:
        if audio.getparams()[:5] != (1, 2, 8000, 38400, "NONE"):
            raise ValueError("信标须为 4.8 秒单声道 8 kHz、16 位 PCM。")
        for _ in range(12):
            pair = []
            for _ in range(2):
                pcm = struct.unpack("<1600h", audio.readframes(1600))
                pair.append(min(100, isqrt(sum(v*v for v in pcm)//1600)//300))
            yield max(pair)


def check_roster():
    task = subprocess.run([sys.executable, "-I", "-B", "-S", "-X", "utf8", "-c", CHILD],
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=10,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if task.stderr or task.stdout.split() != [b"2", b"3"] or task.returncode != 7:
        raise RuntimeError("名册校验未得到预期的缺页结果，已停止。")
    return task.returncode


def prepare_mail(rows):
    """Encode the 31 arrivals before starting the clock. The host owns all envelope fields."""
    from eventlab.rfc_mail import decode_mail

    wire, digest = {}, sha256()
    for row in rows:
        if row[1] != "mail":
            continue
        _, _, key, rev, _, text = row
        ident = key, rev
        if ident not in wire:
            item = EmailMessage(policy=SMTP)
            item["From"] = "shift@example.invalid"
            item["To"] = "desk@example.invalid"  # identical for direct and non-direct mail
            item["Date"] = "Mon, 01 Jan 2024 09:00:00 +0800"
            tag = sha256(text.encode("utf-8")).hexdigest()[:24]
            item["Message-ID"] = f"<{tag}@example.invalid>"
            item.set_content(text, charset="utf-8", cte="base64" if len(wire) % 2 else "quoted-printable")
            if key in ("card", "tray"):
                item.add_alternative("<p>演示用备用版</p>", subtype="html", cte="base64")
                item.set_boundary(f"guide-{tag}")
            wire[ident] = item.as_bytes()
        raw = wire[ident]
        if decode_mail(raw) != text:
            raise ValueError("解码后的正文与固定场景不符。")
        digest.update(len(raw).to_bytes(4, "big") + raw)
    say(f"标准邮件 · 已核对 {len(wire)} 份合成原件，含重投共 31 次。投递顺序摘要 {digest.hexdigest()}")
    return wire


def prepare():
    if not (sys.flags.isolated and sys.dont_write_bytecode and sys.flags.utf8_mode):
        raise ValueError("请用已安装环境的 Python 加 -I -B -X utf8 运行。")
    dist = distribution("agent-event-lab")
    root, module = Path(dist.locate_file("")).resolve(), find_spec("eventlab")
    if dist.version != "0.4.0.dev54":
        raise ValueError("请安装随附的 0.4.0.dev54 版本。")
    if not (root.is_relative_to(Path(sys.prefix).resolve()) and module and module.origin
            and Path(module.origin).resolve() == root / "eventlab/__init__.py"):
        raise ValueError("请核对安装环境。")
    scene = json.loads(checked("scene.json", SCENE).decode("utf-8"))
    readings = tuple(decode_beacon(checked("beacon.wav", BEACON)))
    code = check_roster()
    rows = [r for r in scene["steps"] if r[1] not in ("owner", "once")]
    if Counter(r[1] for r in rows) != dict(mail=31, process=1, open=1, sample=12, close=1):
        raise ValueError("外部信号不完整。")
    for r in rows:
        if r[1] == "sample":
            value = readings[r[3]-1]
            if value != r[5]:
                raise ValueError("波形与预定场景不符。")
            r[5] = value
        elif r[1] == "process":
            if code != r[4]:
                raise ValueError("本机退出码与预定场景不符。")
            r[4] = code
    say(f"安装版本 {dist.version} · 已解码 {len(readings)} 次信标采样，本机已运行一次合成名册校验。")
    return rows, scene["meter"], prepare_mail(rows)


def confirmed(note, turn):
    return (note.kind == "control" and note.origin == ("manual", turn)
            and all(term in note.text for term in CLARIFY[turn - 1][2]))


def review_clarify(plan, receipts, prefix):
    """Confirm actions and consequences from the terminal, including negative examples."""
    controls = [n for n in receipts if n.kind == "control"]
    pushes = [n for n in receipts if n.kind == "push"]
    personal = [n for n in pushes if "个人预警" in n.text]
    low = [n for n in pushes if "偏低" in n.text]
    expected = {"desk", "map", "card", "clock", "west"}
    bodies = {r[2]: r[5] for r in plan if r[1] == "mail"}
    seen = Counter(key for n in pushes for key, body in bodies.items() if body in n.text)
    timeline = [(n.kind, prefix[n.admitted]) for n in receipts
                if n.kind == "control" or n in low or n in personal]
    evidence = (
        ("五次本人回执逐句核对", len(controls) == len(CLARIFY)
         and all(confirmed(n, i) for i, n in enumerate(controls, 1))
         and not any(n.kind in ("answer", "notice", "failure") for n in receipts)),
        ("先追问，原告警照发，补全后生效，撤销后不再预警",
         timeline == [("control", 0), ("push", 3), ("control", 3), ("push", 4),
                      ("control", 4), ("push", 7), ("push", 9), ("control", 10), ("control", 10)]),
        ("个人预警读数和实际提醒线", len(personal) == 2 and all(
            f"导览台，信标强度为 {value} 格，已到预警线 62 格" in n.text
            for n, value in zip(personal, (54, 60)))),
        ("两次原告警保留", len(low) == 2 and all(
            f"导览台，信标强度偏低，当前为{value}格" in n.text for n, value in zip(low, (8, 11)))),
        ("五封直送原文和一次名册缺页", seen == Counter(expected)
         and sum("名册校验失败，应有三页，只收到两页。" in n.text for n in pushes) == 1),
    )
    for label, ok in evidence:
        say(("符合 · " if ok else "有差异 · ") + label)
        if not ok:
            yield label


def review(plan, receipts, demo, clarify=False):
    """Use only acknowledged pushes. The single producer fixes the admitted prefix."""
    prefix, seq = [0], 0
    for _, kind, *fields in plan:
        if kind == "sample":
            seq = fields[1]
        prefix.append(seq)
    pushes = [n for n in receipts if n.kind == "push"]
    personal = [prefix[n.admitted] for n in pushes if "个人预警" in n.text]
    original = [prefix[n.admitted] for n in pushes if "偏低" in n.text and "导览台" in n.text
                and "个人预警" not in n.text]
    counts = {term: sum(term in n.text for n in pushes)
              for term in ("导览器", "路线图", "名册", "访客卡", "挂钟", "西门")}
    say(f"按终端实收核对。个人预警所在采样序号 {personal}，原告警所在采样序号 {original}。")
    say("收件中的关键词次数  " + "  ".join(f"{k} {v}" for k, v in counts.items()))
    if demo:
        expected_reply = {at: pattern for at, _, pattern in DEMO}
        turns = [at for at, kind, *_ in plan if kind == "keyboard"]
        for seq, at in enumerate(turns, 1):
            # Optional arithmetic is the only extra turn. Do not count an echo.
            pattern = expected_reply.get(at, r"^161[。.]?$")
            answers = [n.text for n in receipts if n.origin == ("manual", seq)
                       and n.kind in ("control", "answer")]
            if not any(re.search(pattern, text) for text in answers):
                say(f"演示第 {seq} 句没有收到预期确认或答复。")
                yield "回执"
    if clarify:
        yield from review_clarify(plan, receipts, prefix)
    expected = [2, 6, 9] if demo else [4, 9] if clarify else []
    for label, actual, wanted in (
        ("个人预警", personal, expected), ("原告警", original, [3, 7]),
        ("消息与任务", list(counts.values()), [1, 1, 1, int(not demo), int(not demo), 1]),
        ("主动提醒总数", len(pushes), 9 if demo else 10 if clarify else 8),
        ("未答或失败", sum(n.kind == "failure" for n in receipts), 0),
    ):
        if actual != wanted:
            say(f"未符合预期 · {label} 应为 {wanted}，实收 {actual}。")
            yield label


def review_once(rows, receipts, read_grants):
    """Check linked terminal receipts, never command echoes or input rows."""
    direct = next(r[5] for r in rows if r[1:3] == ["mail", "card"])
    private = [r[5] for r in rows if r[1] == "mail" and r[4] is False]
    pushes = [n for n in receipts if n.kind == "push"]
    answers = [n for n in receipts if n.kind == "answer"]

    def turn(seq, kind):
        hits = [n for n in receipts if n.kind == kind and n.origin == ("manual", seq)]
        return hits[0] if len(hits) == 1 else None

    pause, resume = turn(1, "control"), turn(3, "control")
    original, denied, repeat = (turn(i, "answer") for i in (2, 4, 5))
    terms = ("导览器", "路线图", "名册", "挂钟", "西门", "当前为8格", "当前为11格")
    counts = [sum(t in n.text for n in pushes) for t in terms]
    later = [n for n in pushes if "挂钟" in n.text or "西门" in n.text]
    evidence = (
        ("暂停中只读一次当前直送", pause and original and resume and "暂停" in pause.text
         and receipts.index(pause) < receipts.index(original) < receipts.index(resume)
         and getattr(original, "mail_status", None) == "current" and direct in original.text
         and sum(direct in n.text for n in receipts) == 1 and read_grants == [("card", 1)]),
        ("恢复后两封新信继续送达", resume and re.search("开启|已开|恢复|已打开", resume.text)
         and len(later) == 2 and all(receipts.index(n) > receipts.index(resume) for n in later)),
        ("重投的访客卡未补弹", all("访客卡" not in n.text for n in pushes)),
        ("非直送拒读且未透露内容", denied and "未读取正文" in denied.text
         and not any("器材柜" in n.text or any(body in n.text for body in private) for n in receipts)),
        ("普通查询不沿用一次许可", repeat and "未读取正文" in repeat.text),
        ("仅三条查阅答复", len(answers) == 3),
        ("主动提醒恰好七条", len(pushes) == 7 and counts == [1]*len(terms)),
        ("无失败回执", not any(n.kind == "failure" for n in receipts)),
    )
    say("终端实收  " + "  ".join(f"{term} {count}" for term, count in zip(terms, counts)))
    for label, ok in evidence:
        say(("符合 · " if ok else "有差异 · ") + label)
        if not ok:
            yield label


def shift(args, rows, meter, wire):
    from eventlab.devices import MeterOwner, MeterSession
    from eventlab.spoken_mail import once_term
    from eventlab.mail_selection import same_original
    from eventlab.mailboxes import Mailboxes
    from eventlab.meters import MeterSpec
    from eventlab.rfc_mail import post_eml
    from eventlab.session import MailMessage, terminal

    auto = args.demo or args.listen or args.check_once or args.clarify
    allow_once = args.check_once or args.allow_once
    ticket, read_grants = None, []
    model = None
    if args.model:
        from eventlab.model import LocalModel
        model = LocalModel(args.model, args.port, timeout=12, max_tokens=128)
    spec = replace(MeterSpec(**meter), ttl_ms=meter["ttl_ms"] * args.slow)
    reports = {(r[1], r[2], r[3]): (r[4], r[5]) for r in rows if r[1] in ("mail", "process")}
    stop, versions, receipts = Event(), {}, []
    confirmed_steps = [Event() for _ in CLARIFY]

    def grant(kind):
        def check(key, rev, purpose):
            if versions.get((kind, key)) != rev:
                return False
            flag = reports[kind, key, rev][0]
            if kind == "mail":
                if purpose == "read":
                    # This callback has no owner ID. Bind the exact version here,
                    # then verify the authenticated return address before display.
                    if not (allow_once and flag is True and ticket and ticket.acknowledged
                            and ticket.checked is None and same_original(reports[kind, key, rev][1], ticket.word)):
                        return False
                    ticket.checked = key, rev
                    return True
                return purpose == "invalidate" or (purpose == "push" and flag is True)
            return purpose == {"invalidate"} or (purpose == {"push", "read", "status"} and flag != 0)
        return check

    def report(key, rev, code):
        expected, text = reports["process", key, rev]
        if expected != code:
            raise ValueError("本机任务结果不符")
        return text

    def receive(note):
        nonlocal ticket
        with OUTPUT:
            linked = note.kind == "answer" and isinstance(note, MailMessage) and note.mail_status == "current"
            same_turn = ticket is not None and note.origin == ticket.origin
            if linked:
                if not same_turn or ticket.checked is None:
                    raise RuntimeError("未核实一次查阅的本人回执，已停止。")
                key, rev = ticket.checked
                if versions.get(("mail", key)) != rev or reports["mail", key, rev][1] not in note.text:
                    raise RuntimeError("来信版本发生变化，未显示正文。")
            if terminal(note, show_sequence=True) is not True:
                return False
            receipts.append(note)
            if args.clarify and note.kind == "control" and note.origin is not None:
                turn = note.origin[1]
                if 1 <= turn <= len(CLARIFY) and confirmed(note, turn):
                    confirmed_steps[turn - 1].set()
            if linked:
                read_grants.append(ticket.checked)
            if same_turn:
                if note.kind == "chat":
                    ticket.acknowledged = True
                elif note.kind in ("answer", "failure", "notice", "control"):
                    ticket = None
            return True

    box = Mailboxes({"mail": grant("mail")}, explicit_recipients=True,
                    terminals={"task": (report, grant("process"))})
    desk = MeterSession(box, {"gauge": spec}, warning_ranges={"gauge": (13, 65)},
                        method="focus", slots=args.slots, track_mail=True, allow_once=allow_once,
                        receiver=receive, on_chat_limit="report")
    owner = MeterOwner(box, "manual")
    mail, task = box.mailbox("mail"), box.terminal("task")
    plan = list(rows)
    if args.clarify:
        plan.extend((at, "keyboard", text) for at, text, _ in CLARIFY)
        plan.sort(key=lambda row: row[0])
    elif args.check_once:
        plan.extend((at, "keyboard", text) for at, text in CHECK_ONCE)
        plan.sort(key=lambda row: row[0])
    elif args.demo:
        plan.extend((at, "keyboard", text) for at, text, _ in DEMO)
        if model:
            plan.append((545, "keyboard", "每箱 23 支，7 箱共有多少支？只写数字。"))
        plan.sort(key=lambda row: row[0])
    seq = worst = 0
    accepted = Counter()

    def submit(text):
        nonlocal seq, ticket
        if allow_once and text.startswith("只查一次来信"):
            if ticket is not None:
                raise ValueError("请等本次查阅回执再查下一封。")
            term = once_term(text)
            if term is None or not text.startswith("只查一次来信 "):
                raise ValueError("请给出一个正文关键词或同一封里同时包含的两个词。")
            ticket = Lookup(("manual", seq + 1), term)
            try:
                owner.post_once(seq + 1, text)
            except Exception:
                ticket = None
                raise
        else:
            owner.post(seq + 1, text)
        seq += 1

    def send():
        nonlocal worst
        start, ports = box.clock(), []
        blocked, first_sent = False, None
        for at, kind, *fields in plan:
            due = start + at * args.slow
            if stop.wait(max(0, due - box.clock()) / 1000):
                return
            if kind == "keyboard":
                if args.clarify:
                    if blocked:
                        continue
                    if seq and not confirmed_steps[seq - 1].is_set():
                        say(f"第 {seq} 句缺少有效终端回执，停止后续演示键盘，外部信号照常送入。")
                        blocked = True
                        continue
                    if not seq:
                        first_sent = box.clock()
                    elif seq == 1 and box.clock() - first_sent >= 45000:
                        say("补充设备名已超时，停止后续演示键盘。")
                        blocked = True
                        continue
                say(f"  演示键盘 · {fields[0]}")
                submit(fields[0])
                continue
            if kind in ("mail", "process"):
                key, rev, flag, text = fields
                versions[kind, key] = max(rev, versions.get((kind, key), 0))
                if kind == "mail":
                    event = post_eml(mail, wire[key, rev], key=key, seq=rev, direct=flag)
                    if event.value != text or event.recipient is not flag or event.seq != rev:
                        raise RuntimeError("标准邮件与核准的收件范围、版本或原文不一致。")
                else:
                    say(f"  送入 · 本机名册任务退出码 {flag}")
                    task.post(key, rev, flag)
            elif kind == "open":
                ports.append(desk.open("gauge"))
            elif kind == "close":
                ports[fields[0]-1].close()
            elif kind == "sample":
                gen, number, sampled, value = fields
                say(f"  送入 · WAV 第 {number} 次采样 {value}{spec.unit}")
                ports[gen-1].post(number, start + sampled * args.slow, value)
            accepted[kind] += 1
            worst = max(worst, box.clock() - due)
        if not auto:
            say("信号已送完，设备已断开。仍可查设置，输入“退出”结束。")

    def failed(future):
        if future.exception() is not None and not stop.is_set():
            stop.set()
            box.close()
            if not auto:
                say("投递或收件失败。请按回车结束，已显示的内容可供核对。")

    def help_text():
        say("导览台的信标强度低于63格时提醒我   |   请把导览台的预警设为50格   |   取消导览台的个人预警")
        say("也可输入“请在低于六十三格时提醒我”，收到缺设备名的回执后，下一句输入“设备是导览台”。")
        say("查看导览台的个人预警   |   查设备 导览台   |   暂停邮件提醒   |   恢复邮件提醒")
        say("只提醒还需要我处理的来信   |   直送邮件都提醒我   |   查看来信筛选")
        if allow_once:
            say("暂停后可输入“只查一次来信 访客卡”或“只查一次来信 同时包含「访客卡」「标记」”。")
            say("收到答复再输入“恢复邮件提醒”。")
        say("每次输一句，等回执。个人预警可设 13 至 65 格。“帮助”重看说明，“退出”停止。")

    mode = ("补全设备名" if args.clarify else "单次查阅核对" if args.check_once
            else "演示键盘" if args.demo else "只听" if args.listen else "本人键盘")
    say(f"导览台 · {mode} · {len(rows)} 条外部信号 · {args.slow} 倍慢放 · 约 {rows[-1][0]*args.slow/1000:.1f} 秒")
    say("缩进的“送入”和“演示键盘”是输入。实际收件请看“提醒”“偏好”和“答复”。不采集麦克风。")
    say(f"普通问题将发送给本机模型，最多请求 {args.calls} 次。" if model else "离线模式，未启用模型。")
    if allow_once:
        say("已允许本人按次查阅当前直送合成件。普通查信不沿用本次许可。")
    if not auto:
        help_text()
    with ThreadPoolExecutor(2) as pool:
        consumer = pool.submit(desk.run, model, max_calls=args.calls if model else 0)
        producer = pool.submit(send)
        for future in (consumer, producer):
            future.add_done_callback(failed)
        try:
            if auto:
                producer.result()
            else:
                for line in sys.stdin:
                    text = line.strip()
                    if text == "退出" or stop.is_set():
                        break
                    if text == "帮助":
                        help_text()
                    elif text:
                        try:
                            submit(text)
                        except ValueError:
                            say("这行未受理。请单独输入一句本人提问或设置。")
        finally:
            stop.set()
            try:
                producer.result()
            finally:
                box.close()
        result = consumer.result()
    sent = sum(accepted.values())
    say(f"受理外部信号 {sent}/{len(rows)}，来信 {accepted['mail']}，任务 {accepted['process']}，"
        f"信标采样 {accepted['sample']}，连接变更 {accepted['open']+accepted['close']}。本人输入 {seq} 句。")
    written = Counter(n.kind for n in receipts)
    say(f"终端确认主动提醒 {written['push']} 条，个人答复 {written['answer']} 条，偏好回执 {written['control']} 条，"
        f"模型请求 {result['calls']} 次。外部投递最大滞后 {worst} ms。")
    if (written["push"], written["answer"]) != (result["alerts"], result["answers"]):
        raise SystemExit("接收器确认和会话计数不一致。")
    if allow_once:
        say(f"经授权送达的单次原件 {len(read_grants)} 封，已计入个人答复。")
        if result["calls"]:
            raise SystemExit("单查模式出现非预期请求。")
    if result["received"] != sent + seq or (auto and sent != len(rows)):
        raise SystemExit("接入总数不一致，本场不完整。")
    if args.clarify and (result["calls"] or seq != len(CLARIFY)
                         or not all(step.is_set() for step in confirmed_steps)):
        raise SystemExit("补全设备名场未收到全部五次确认，或存在非预期的模型调用。")
    if auto:
        checks = (review_once(rows, receipts, read_grants) if args.check_once
                  else review(plan, receipts, args.demo, args.clarify))
        if list(checks):
            raise SystemExit("本场核对有差异，请保留上面的实收。")


def main():
    parser = argparse.ArgumentParser(description="离线导览台回放，默认只接受本人键盘指令。", allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--demo", action="store_true", help="按固定时点输入本人指令，结束后核对提醒")
    modes.add_argument("--clarify", action="store_true", help="先收到缺设备名回执，再用下一句补全，验证生效与撤销")
    modes.add_argument("--listen", action="store_true", help="不加本人输入，结束后核对原提醒")
    modes.add_argument("--check-once", action="store_true", help="本人单查、拒读及恢复的离线核对")
    modes.add_argument("--allow-once", action="store_true", help="手动离线场中允许本人明确单次查阅")
    parser.add_argument("--slow", type=int, choices=range(1, 31), metavar="1..30")
    parser.add_argument("--model", help="仅显式连接已就绪的可信本机模型")
    parser.add_argument("--port", type=int, default=11434)
    parser.add_argument("--slots", type=int, default=1, choices=(1, 2))
    parser.add_argument("--calls", type=int, default=4, choices=range(1, 9))
    args = parser.parse_args()
    if args.slow is None:
        args.slow = 1 if args.demo or args.listen or args.check_once or args.clarify else 10
    if args.model is not None and (args.check_once or args.allow_once or args.clarify):
        parser.error("单次查阅和补全设备名演示只在离线场开启，请去掉 --model。")
    if not 1 <= args.port <= 65535 or (args.model is not None and
            (args.listen or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.:/-]{0,95}", args.model))):
        parser.error("请核对端口与本机模型名。只听模式不使用模型。")
    try:
        shift(args, *prepare())
    except KeyboardInterrupt:
        raise SystemExit("已中断，未完成收件核对。") from None
    except subprocess.TimeoutExpired:
        raise SystemExit("名册校验超时，未开始值班。") from None
    except (ValueError, OSError, ImportError, RuntimeError, TypeError, OverflowError) as exc:
        raise SystemExit(f"未完成 · {type(exc).__name__} · {exc}") from None


if __name__ == "__main__":
    main()
