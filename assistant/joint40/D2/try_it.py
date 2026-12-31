"""Interactive synthetic shift, using only the installed dev40 receiver."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from threading import Event, Lock
import argparse, json, re, runpy, sys

DEFAULT = Path(__file__).resolve().parents[1] / "D/first/scene.json"
INDEX = "d24f6eb0730ecd319507d234e54723bbf8295094c69e8335651d227b78415037"
SAMPLE = "0715c1ab7c4fbebc5682dcdfa40f2280b7943ddf3d848f11ab2fcf96adbba0ed"
OUTPUT = Lock()


def say(text):
    with OUTPUT:
        print(text, flush=True)


def verify(ok):
    if not ok:
        raise ValueError("输入或安装不符合要求")


def load(args):
    root = Path(sys.prefix).resolve().parent
    raw = (root/"SHA256.json").read_bytes()
    verify(sha256(raw).hexdigest() == INDEX)
    manifest = json.loads(raw)
    base = root/"measurements/portable"
    for path in [root/"bench/compare_raw.py", *(base/n for n in
                 ("run.py", "stream.py", "scoped.py", "policies.py"))]:
        verify(path.resolve() == path and
               sha256(path.read_bytes()).hexdigest() == manifest[path.relative_to(root).as_posix()])
    loader = runpy.run_path(str(base/"run.py"))
    stream = loader["installed"]()
    source = args.scene or DEFAULT
    verify(source.is_file() and source.suffix.lower() == ".json")
    scene = loader["read"](source, SAMPLE if args.scene is None else None)
    verify(type(scene["steps"]) is list and len(scene["steps"]) <= 96)
    # Neither the sample's control lines nor a replacement file can drive the owner.
    rows = [r for r in scene["steps"] if r[1] not in ("owner", "once")]
    spec = stream.validate(dict(scene, steps=rows))
    verify(0 < spec.ttl_ms <= 60000 and spec.maximum < 2**31)
    reports, generation = {}, 0
    for row in rows:
        verify(type(row) is list)
        kind = row[1]
        if kind in ("process", "mail"):
            key, rev, flag, text = row[2:]
            verify(re.fullmatch("[a-z0-9_-]{1,64}", key) and type(rev) is int and 0 < rev < 2**63)
            verify(text.strip() and reports.setdefault((kind,key,rev),(flag,text)) == (flag,text))
            if kind == "process":
                verify(-(2**31) <= flag < 2**32)
        elif kind == "open":
            generation += 1
        else:
            verify(all(type(v) is int for v in row[2:]) and 1 <= row[2] <= generation)
            if kind == "sample":
                verify(0 < row[3] < 2**63 and 0 <= row[5] <= spec.maximum)
    return stream, rows, replace(spec, ttl_ms=spec.ttl_ms*args.slow), reports


def shift(args, stream, rows, spec, reports):
    from eventlab.model import LocalModel
    from eventlab.session import terminal
    model = LocalModel(args.model, args.port, timeout=12, max_tokens=128) if args.model else None
    stop, versions = Event(), {}

    def grant(kind):
        def check(key, rev, purpose):
            if versions.get((kind,key)) != rev:
                return False
            marked = reports[kind,key,rev][0]
            if kind == "mail":
                return purpose == "invalidate" or (purpose == "push" and marked is True)
            return purpose == {"invalidate"} or (purpose == {"push","read","status"} and marked != 0)
        return check

    def caption(key, rev, code):
        expected, text = reports["process",key,rev]
        verify(code == expected)
        return text

    def receive(note):
        with OUTPUT:
            return terminal(note, show_sequence=True)

    box = stream.Mailboxes({"mail":grant("mail")}, explicit_recipients=True,
                           terminals={"task":(caption,grant("process"))})
    desk = stream.MeterSession(box, {"gauge":spec}, method="focus", slots=args.slots,
                               track_mail=True, receiver=receive, on_chat_limit="report")
    owner = stream.MeterOwner(box)
    mail, task = box.mailbox("mail"), box.terminal("task")

    def send():
        start, ports = box.clock(), []
        for at,kind,*fields in rows:
            due = start + at*args.slow
            if stop.wait(max(0,due-box.clock())/1000) or stop.is_set():
                return
            if kind in ("mail","process"):
                key,rev,flag,text = fields
                versions[kind,key] = max(rev, versions.get((kind,key),0))
                if kind == "mail":
                    mail.post(key,rev,text,direct=flag)
                else:
                    task.post(key,rev,flag)
            elif kind == "open":
                ports.append(desk.open("gauge"))
            elif kind == "close":
                ports[fields[0]-1].close()
            elif kind == "sample":
                gen,seq,sampled,value = fields
                ports[gen-1].post(seq,start+sampled*args.slow,value)
        say("外部信号已全部送入。还可以提问或核对设置。输入“退出”结束。")

    def failed(future):
        if future.exception() is not None and not stop.is_set():
            stop.set()
            box.close()
            say("接入或写出失败，本场已停。按回车结束。")

    def help_text():
        say("输入“请暂停来信提醒”，等回执。设备和校验仍可提醒。输入“请恢复来信提醒”重新接收新信。")
        say(f"输入“查设备 {spec.name}”看当前读数，输入“/查”看设置。“帮助”重看说明，“退出”结束。")

    say(f"合成值班开始，外部信号持续约 {rows[-1][0]*args.slow/1000:.1f} 秒。每次只输入一句。")
    say(f"普通问题将送给本机模型，最多请求 {args.calls} 次。" if model else
        "离线模式。可查设备、调提醒，未开启普通问答。")
    help_text()
    with ThreadPoolExecutor(2) as pool:
        consumer = pool.submit(desk.run, model, max_calls=args.calls if model else 0)
        producer = pool.submit(send)
        for future in (consumer,producer):
            future.add_done_callback(failed)
        try:
            seq = 0
            for line in sys.stdin:
                text = line.strip()
                if text == "退出" or stop.is_set():
                    break
                if text == "帮助":
                    help_text()
                elif text:
                    try:
                        owner.post(seq+1,text)
                        seq += 1
                    except ValueError:
                        say("这行未送入。请只输入一行本人提问或设置，按“帮助”看例子。")
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            try:
                producer.result()
            finally:
                box.close()
        result = consumer.result()
    say(f"本场结束。已接入 {result['received']-seq}/{len(rows)} 个外部信号，本人输入 {seq} 句。"
        f"提醒 {result['alerts']} 条，答复 {result['answers']} 条，模型请求 {result['calls']} 次。")


def main():
    p = argparse.ArgumentParser(description="合成值班，只有本人键盘或可信标准输入能发指令。", allow_abbrev=False)
    p.add_argument("--scene", type=Path, help="本人认可的本机合成场景 JSON，忽略其中所有本人输入")
    p.add_argument("--slow", type=int, default=15, help="投递和设备时钟放慢倍数，1 到 30，默认 15")
    p.add_argument("--model", help="已就绪的可信本机模型名，默认不用模型")
    p.add_argument("--port", type=int, default=11434, help="仅连接 127.0.0.1")
    p.add_argument("--slots", type=int, choices=(1,2), default=1)
    p.add_argument("--calls", type=int, default=4, help="普通问答请求上限，1 到 8")
    args=p.parse_args()
    if not (1 <= args.slow <= 30 and 1 <= args.calls <= 8 and 1 <= args.port <= 65535):
        p.error("请核对放慢倍数、请求上限和端口")
    if args.model is not None and not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.:/-]{0,95}",args.model):
        p.error("请核对本机模型名")
    try:
        loaded=load(args)
    except Exception:
        raise SystemExit("未启动。请使用 dev40 包内的已安装环境，以 -I -B -X utf8 运行，并核对合成场景格式。") from None
    try:
        shift(args,*loaded)
    except Exception:
        raise SystemExit("本次未完成。请核对本机环境、输入和收件，未确认的内容不算送达。") from None


if __name__=="__main__":
    main()
