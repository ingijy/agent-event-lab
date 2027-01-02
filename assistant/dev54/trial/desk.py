"""A live desk for the bundled synthetic shift. Local Q&A is explicitly opt-in."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from hashlib import sha256
from http.client import HTTPException
from importlib.abc import SourceLoader
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import re
import sys
from threading import Event, Lock
from weakref import WeakValueDictionary


TRY_IT_SHA256 = "8e651449e11b10fbc19e502488ec53aed7754e8aa4d09f8420d6b8155079649e"


def shift_module():
    path = Path(__file__).resolve().with_name("try_it.py")
    if not (sys.flags.isolated and sys.dont_write_bytecode and sys.flags.utf8_mode):
        raise ValueError("请用随包环境的 python -I -B -X utf8 运行。")
    if path.resolve() != path or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("请核对同目录的 try_it.py。")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != TRY_IT_SHA256:
        raise ValueError("试用脚本与本版不一致，请使用同一包内的原件。")

    class Checked(SourceLoader):
        def get_filename(self, fullname):
            return str(path)

        def get_data(self, filename):
            if filename != str(path):
                raise OSError("只允许加载已核对的原件")
            return raw

    spec = spec_from_file_location("_guide_shift", path, loader=Checked())
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# A second producer on the same session as mail, local checks and the beacon.
# Visibility comes from the host, never from a message's text.
PUBLIC_TOPICS = ("接驳路线", "讲解顺序")
GROUP = (
    ("接驳路线改到西门，车辆已就位。", True),
    ("讲解顺序先石刻后拓片。", True),
    ("接驳路线内部记录 · 蓝卡密号", False),
    ("休息区的椅子已摆好", True), ("纪念章放在左手边", True),
    ("寄存柜还有空位", True), ("红绳在接待台", True),
    ("留言簿已换新", True), ("雨伞架已经擦干", True),
    ("白板笔已经领到", True), ("出口贴好指示牌了", True),
    ("现场用水已到", True), ("讲台的插座恢复供电", True),
    ("@我 有人在服务台等你，请过去签收证件。", True),
)


def group_allowed(key, seq, purpose):
    if purpose != "preview" or seq != 1 or not (m := re.fullmatch(r"desk_[1-9][0-9]*_([0-9]{1,2})", key)):
        return False
    i = int(m[1])
    return i < len(GROUP) and GROUP[i][1]


# Arrival time and item key only. The immutable feed and its grants are separate.
BOARD = (
    (90, "board", "early", "换展布置从东廊开始。"),
    (1800, "board", "open", "换展请走北廊，西廊关闭。"),
    (1905, "board", "other", "茶点已送到南厅。"),
    (2025, "board", "closed", "换展登记簿在红箱内。"),
    (2630, "board", "later", "换展用的推车已归库。"),
)
DEMO = (
    (150, "展讯有「换展」就通知我", "notice", "已关注。"),
    (310, "关注设置", "notice", "本次关注"),
    (455, "暂停邮件提醒", "control", "暂停"),
    (745, "只查一次来信 访客卡", "answer", "只查一次"),
    (935, "只查一次来信 托盘", "answer", "未读取正文"),
    (1090, "恢复邮件提醒", "control", "开启"),
    (1240, "查来信 访客卡", "answer", "未读取正文"),
    (1390, "请在低于六十三格时提醒我", "control", "设备是"),
    (1540, "设备是导览台", "control", "不超过 62 格"),
    (2230, "展讯的「换展」以后不用提醒我了", "notice", "已取消这项关注。"),
    (2420, "关注设置", "notice", "本次没有关注。"),
    (4200, "取消导览台的个人预警", "control", "已撤销"),
    (4350, "查看导览台的个人预警", "control", "未设置"),
)


def correct(note, seq):
    _, _, kind, term = DEMO[seq - 1]
    if note.kind != kind or term not in note.text:
        return False
    if seq in (1, 2, 10, 11):
        active = (("board", "换展"),) if seq in (1, 2) else ()
        return (note.label == "关注设置" and getattr(note, "active", None) == active
                and (not active or "换展" in note.text))
    return seq != 8 or "设置未变" in note.text


def verify(plan, notes, grants, result, versions, access_checks, writes):
    from eventlab.topics import TopicReceipt
    pushes = [n for n in notes if n.kind == "push"]
    actual = [n for n in notes if n.kind not in ("push", "chat")]
    if (len(actual) != len(DEMO) or any(n.origin != ("manual", i) or not correct(n, i)
                                        for i, n in enumerate(actual, 1))):
        raise ValueError("本人回执有缺漏、错序或执行结果不符。")
    samples, bodies = [0], {}
    for row in plan:
        samples.append(row[3] if row[1] == "sample" else samples[-1])
        if row[1] in ("mail", "process", "board"):
            bodies[row[2]] = row[-1]
    delivered = Counter(k for k, body in bodies.items() for n in pushes if body in n.text)
    if delivered != Counter(("desk", "map", "roster", "clock", "west", "open")):
        raise ValueError("来信、名册或展讯实收有误。请核对暂停、恢复和关注范围。")
    if versions != [(1, 1), (2, 1), (10, 2), (11, 2)]:
        raise ValueError("直接关注和取消应各改一次版本，两次查询不能改动设置。")
    topic = next(n for n in pushes if bodies["open"] in n.text)
    pos = notes.index(topic)
    shown = [(i, key) for i, note in enumerate(notes) for _, _, key, body in BOARD if body in note.text]
    if (not isinstance(topic, TopicReceipt) or topic.reference != "F1" or topic.status != "current"
            or topic.previous is not None or "F1 · 展讯 · " not in topic.text
            or shown != [(pos, "open")] or not notes.index(actual[1]) < pos < notes.index(actual[9])):
        raise ValueError("展讯未在关注生效期间以当前专题原件送达。")
    required = {("open", "read", True), ("open", "push", True), ("closed", "read", False)}
    if (not required.issubset(access_checks)
            or writes != [(pos, "board", "open", 1, frozenset({"read", "push"}), True)]):
        raise ValueError("展讯读权、推送权、拒读记录或终端写出前的版本核对不符。")
    if (grants != [("card", 1)] or bodies["card"] not in actual[3].text
            or sum(bodies["card"] in n.text for n in notes) != 1
            or any(bodies["tray"] in n.text or bodies["closed"] in n.text for n in notes)):
        raise ValueError("单次许可或来源权限核对失败。")
    low = [(samples[n.admitted], n.text) for n in pushes if "偏低" in n.text]
    warn = [(samples[n.admitted], n.text) for n in pushes if "个人预警" in n.text]
    if (len(pushes) != 10 or [s for s, _ in low] != [3, 7] or [s for s, _ in warn] != [4, 9]
            or any(f"当前为{v}格" not in text for (_, text), v in zip(low, (8, 11)))
            or any(f"为 {v} 格，已到预警线 62 格" not in text for (_, text), v in zip(warn, (54, 60)))):
        raise ValueError("请核对两次原告警、两次个人预警和撤销后的实收。")
    if (result["received"], result["alerts"], result["calls"]) != (len(plan), 10, 0):
        raise ValueError("会话的输入、提醒或调用计数与本场不符。")


class ExplicitQuestions:
    """One grant per admitted literal owner question. Never synthesize one from a reply."""
    def __init__(self, name, port, say, originals):
        from eventlab.model import LocalModel
        self.client = LocalModel(name, port, timeout=12, max_tokens=128, cancel_replaced=True)
        self.say, self.ending = say, Event()
        self.lock, self.grants, self.started = Lock(), WeakValueDictionary(), []
        self.originals = tuple(text.rstrip("。？！!?") for text in originals)

    def ask(self, owner, seq, question):
        from eventlab.session import _dependent_question
        if (not question or _dependent_question(question)
                or re.search(r"来信|邮件|原件|原文|展讯|(?:这|那|上一)封|上面|刚才|刚刚|上次|前文|"
                             r"继续|接着说|(?:^|[^A-Za-z0-9])[RF][1-9][0-9]*", question)
                or any(body and body in question for body in self.originals)):
            raise ValueError("请用“问 ”加一条独立的合成问题，不要引用原件或接续上文。")
        # A worker can start as soon as the event enters the queue. Bind the exact
        # accepted object before that worker can inspect this one-time grant.
        with self.lock:
            self.grants[seq] = owner.ask_text(seq, question)

    def __call__(self, job):
        from eventlab.model import ClientStop, StreamError
        from eventlab.owner import _LiteralQuestion
        from eventlab.questions import QuestionJob

        if (type(job) is not QuestionJob or job.kind != "chat" or len(job.events) != 1
                or job.cards or job.context):
            raise StreamError("未向模型提交非普通问题")
        event, = job.events
        messages = job.messages()
        with self.lock:
            if (type(event) is not _LiteralQuestion or event.key != "manual"
                    or self.grants.pop(event.seq, None) is not event
                    or len(messages) != 2 or messages[0]["role"] != "system"
                    or messages[1] != {"role": "user", "content": event.value}
                    or self.ending.is_set()):
                raise StreamError("未获本次独立提问许可或已退出")
            self.started.append(event.seq)
        self.say(f"  本机请求 · 本人第 {event.seq} 句 · 独立问题 {len(event.value)} 字")
        try:
            return self.client(job, interrupt=self.ending.is_set)
        except ClientStop:
            if job.wait_cancelled():
                raise
            raise StreamError("退出时中止了回答") from None
        except (OSError, HTTPException):
            # A failed local connection must not shut down producers or the keyboard.
            raise StreamError("本机问答服务未完成请求") from None


def run(demo, once, slow, *, model=None, port=11434, slots=1, calls=4):
    if model is not None and (demo or once):
        raise ValueError("本机问答仅用于不启用单查的手动场。")
    t = shift_module()
    rows, meter, wire = t.prepare()
    from eventlab.hub import EventHub, Feed
    from eventlab.integrated import IntegratedSession
    from eventlab.mail_selection import same_original
    from eventlab.meters import MeterSpec
    from eventlab.rfc_mail import post_eml
    from eventlab.session import MailMessage, Source, terminal
    from eventlab.spoken_mail import once_term

    news = {k: {"version": 1, "text": body} for _, _, k, body in BOARD}
    mail = {(r[2], r[3]): (r[4], r[5]) for r in rows if r[1] == "mail"}
    _, _, job, revision, code, report = next(r for r in rows if r[1] == "process")
    originals = [r[-1] for r in rows + list(BOARD) if r[1] in ("mail", "process", "board")]
    originals.extend(text for text, _ in GROUP)
    provider = ExplicitQuestions(model, port, t.say, originals) if model is not None else None
    current, notes, grants, ready = {}, [], [], [Event() for _ in DEMO]
    ticket, seq, stop = None, 0, Event()

    versions, access_checks, writes = [], [], []

    def allowed(person, key, rev, use):
        return (person == "guide" and key in {"early", "open", "other", "later"}
                and rev == 1 and use in {"read", "push"})

    def permit(person, key, rev, use):
        ok = allowed(person, key, rev, use)
        if demo and person == "guide" and rev == 1:
            access_checks.append((key, use, ok))
        return ok

    def check_topic(access):
        # The host's snapshots and grants never change during this synthetic shift.
        ok = (access.source == "board" and access.purposes in ({"read"}, {"read", "push"})
              and access.key in news and access.version == news[access.key]["version"]
              and all(allowed(access.person, access.key, access.version, use) for use in access.purposes))
        if demo:
            writes.append((len(notes), access.source, access.key, access.version, access.purposes, ok))
        return nullcontext(ok)

    def check_mail(key, rev, use):
        if current.get(key) != rev or mail[key, rev][0] is not True:
            return False
        if (use == "read" and once and ticket and ticket.acknowledged and ticket.checked is None
                and same_original(mail[key, rev][1], ticket.word)):
            ticket.checked = key, rev
            return True
        return use == "push"

    def check_task(key, rev, uses):
        return (key, rev) == (job, revision) and code != 0 and uses == {"push", "read", "status"}

    def receive(note):
        nonlocal ticket
        with t.OUTPUT:
            own = ticket is not None and note.origin == ticket.origin
            original = isinstance(note, MailMessage) and note.kind == "answer" and note.mail_status == "current"
            if original:
                if not own or not ticket.checked:
                    raise RuntimeError("单查回执未绑定，已停止显示。")
                key, rev = ticket.checked
                if current.get(key) != rev or mail[key, rev][1] not in note.text:
                    raise RuntimeError("单查版本或正文不符，已停止显示。")
            if terminal(note, show_sequence=True) is not True:
                return False
            notes.append(note)
            if original:
                grants.append(ticket.checked)
            if own:
                if note.kind == "chat":
                    ticket.acknowledged = True
                else:
                    ticket = None
            if demo and note.origin and note.origin[0] == "manual":
                i = note.origin[1]
                if 1 <= i <= len(DEMO) and correct(note, i):
                    if i in (1, 2, 10, 11):
                        versions.append((i, app.topic_revision))
                    ready[i - 1].set()
            return True

    board = Feed(news.get, permit, columns={"version": "version", "text": "text"})
    hub = EventHub("guide", {"board": board}, mail={"mail": check_mail},
                   terminals={"task": (report, check_task)})
    meter["ttl_ms"] *= slow
    group = Source(hub, "group") if not demo else None
    batch = 0
    app = IntegratedSession(hub, {"gauge": MeterSpec(**meter)}, urgent_low=("gauge",),
                            instant_topics=("board",), topic_gate=check_topic,
                            source_labels={"board": "展讯"}, warning_ranges={"gauge": (13, 65)},
                            allow_once=once, receiver=receive, method="focus", window=30,
                            preview_topics=PUBLIC_TOPICS if group else (),
                            group_review=group_allowed if group else None,
                            slots=slots, work="local", conversation=False, on_chat_limit="report")
    inbox, stream = hub.mailbox("mail"), hub.port("board")
    plan = rows + list(BOARD)
    if demo:
        plan.extend((at, "key", text) for at, text, *_ in DEMO)
    plan.sort(key=lambda row: row[0])

    def submit(text):
        nonlocal ticket, seq
        if ticket:
            raise ValueError("请先等本次单查回执。")
        word = once_term(text) if once else None
        if word:
            ticket = t.Lookup(("manual", seq + 1), word)
        try:
            if provider and text.startswith("问 "):
                provider.ask(app.owner, seq + 1, text[2:].strip())
            else:
                if provider:
                    from eventlab.questions import parse_edit
                    edit = parse_edit(text)
                    if text.startswith("改答 ") or edit and (edit.replacement or edit.fragment):
                        raise ValueError("替换问题请用“问 ”单独提交，撤回请用“/撤 题号”。")
                app.owner.submit(seq + 1, text)
        except Exception:
            ticket = None
            raise
        seq += 1

    def send():
        start, blocked = hub.clock(), False
        for at, kind, *data in plan:
            if stop.wait(max(0, start + at * slow - hub.clock()) / 1000):
                return
            if kind == "key":
                if not blocked and seq and not ready[seq - 1].is_set():
                    t.say(f"第 {seq} 句没有按时收到有效回执。停止演示键盘，外部信号继续。")
                    blocked = True
                if not blocked:
                    t.say(f"  键盘 {seq + 1} · {data[0]}")
                    try:
                        submit(data[0])
                    except ValueError as exc:
                        t.say(f"演示键盘未受理，外部信号继续。{exc}")
                        blocked = True
            elif kind == "mail":
                key, rev, direct, _ = data
                current[key] = rev
                post_eml(inbox, wire[key, rev], key=key, seq=rev, direct=direct)
            elif kind == "board":
                t.say("  展讯送入一条，按本次关注和权限核对。")
                result, = stream.notify(data[0])
                if result.issue != "unknown_audience":
                    raise RuntimeError("展讯来源状态异常。")
            elif kind == "process":
                hub.terminal("task").post(job, revision, code)
            elif kind == "open":
                port = app.open("gauge")
            elif kind == "sample":
                _, n, sampled, value = data
                t.say(f"  信标 {n} · {value} 格")
                port.post(n, start + sampled * slow, value)
            elif kind == "close":
                port.close()
        if not demo:
            t.say("本场来源已送完，仍可查设置。输入“退出”结束。")

    t.say("导览台 · 31 次标准邮件，5 次展讯，一次名册校验和 12 笔信标。只将本人输入交给键盘。")
    if provider:
        t.say(f"本机 Ollama · 127.0.0.1:{port} · {model} · 并发 {slots} · 至多 {calls} 次请求")
        t.say("只提交“问 ”开头的独立合成问题。试试“问 每箱23支，7箱共有多少支？” 再直接输入偏好。")
    else:
        t.say("本场离线。普通提问用“问 ”开头，需在手动场用 --model 显式连接本机问答。")
    if not demo:
        t.say("工作群话题有接驳路线和讲解顺序。说说想在群外先看到什么。核对选项后再输入 /来一批。")
        t.say("可试 展讯有「换展」就通知我 ｜ 暂停邮件提醒 ｜ 请在低于六十三格时提醒我 ｜ 退出")
        t.say("本场展讯支持直接关注和取消。输入“关注设置”核对，board 代表展讯。")
        if not provider:
            t.say("已允许本人明确按次查阅。" if once else "单查默认关闭，需用 --allow-once 开启。")
        else:
            t.say("本机问答场关闭邮件按次查阅。输入“退出”停止投递并请求结束在途问答。")
    def failed(future):
        if future.exception() and not stop.is_set():
            stop.set()
            if not demo:
                t.say("本场出现错误。请按回车查看结果。")

    with ThreadPoolExecutor(2) as pool:
        consumer = pool.submit(app.run, provider, max_calls=calls if provider else 0)
        producer = pool.submit(send)
        for f in (consumer, producer):
            f.add_done_callback(failed)
        try:
            if demo:
                producer.result()
            else:
                for line in sys.stdin:
                    text = line.strip()
                    if text == "退出" or stop.is_set():
                        if provider:
                            provider.ending.set()
                        break
                    if text == "/来一批":
                        batch += 1
                        t.say(f"  群消息第 {batch} 批 · 留意单独提醒和两秒后的节选。")
                        for i, (body, _) in enumerate(GROUP):
                            group.post(f"desk_{batch}_{i}", 1, body)
                    elif text:
                        try:
                            submit(text)
                        except ValueError as exc:
                            t.say(f"本句未受理。{exc}")
        except KeyboardInterrupt:
            if provider:
                provider.ending.set()
            raise
        finally:
            stop.set()
            try:
                producer.result()
            finally:
                hub.close()
        result = consumer.result()
    t.say(f"会话收妥 {result['received']} 次输入，终端确认 {result['alerts']} 条主动提醒。")
    if provider:
        t.say(f"本机问答尝试 {len(provider.started)}/{calls} 次，"
              f"对应本人输入序号 {provider.started}，未答 {result.get('unanswered', 0)} 次。")
    if demo:
        verify(plan, notes, grants, result, versions, access_checks, writes)
        t.say("核对通过 · 13 次本人回执，10 条主动提醒，1 次获准单查，模型调用 0 次。")
        t.say("展讯关注和取消各生效一次，两次查询未改设置。5 条展讯中只推送了获准原文 F1。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="导览台的同一键盘", allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="演示并核对，含一次查阅")
    mode.add_argument("--allow-once", action="store_true", help="手动场允许本人明确按次查阅")
    mode.add_argument("--model", help="手动场连接已就绪的本机 Ollama，限独立合成问题")
    parser.add_argument("--type", dest="manual", action="store_true", help="本人键盘输入（默认），可选单查或本机问答")
    parser.add_argument("--port", type=int, default=11434)
    parser.add_argument("--slots", type=int, default=1, choices=(1, 2))
    parser.add_argument("--calls", type=int, default=4, choices=range(1, 9))
    parser.add_argument("--slow", type=int, choices=range(1, 31), metavar="1..30")
    args = parser.parse_args()
    if args.manual and args.demo:
        parser.error("--type 手动输入与 --demo 自动演示只能选一个。")
    if not 1 <= args.port <= 65535 or (args.model is not None and not re.fullmatch(
            r"[A-Za-z0-9_][A-Za-z0-9_.:/-]{0,95}", args.model)):
        parser.error("请核对本机端口和模型名。")
    try:
        run(args.demo, args.demo or args.allow_once, args.slow or (1 if args.demo else 20),
            model=args.model, port=args.port, slots=args.slots, calls=args.calls)
    except (ImportError, ValueError, RuntimeError, OSError, KeyboardInterrupt) as exc:
        raise SystemExit(f"未完成 · {type(exc).__name__} · {exc}") from None
