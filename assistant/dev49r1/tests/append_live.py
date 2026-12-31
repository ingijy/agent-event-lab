"""Black-box test of a local follow_inbox.py. No import from the target."""
import argparse
import json
from pathlib import Path
from queue import Queue, Empty
import re
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep

AM, PM = "@我 报销面签 上午场", "@我 报销面签 下午场"
QUIET, FINAL = "@我 入库联待核", "@我 装箱交接"
NOTE = re.compile(r"^\s*\d+\s+ms\s+(\S+)\s+(.*)$")


def row(key, seq, value):
    return (json.dumps(dict(key=key, seq=seq, value=value), ensure_ascii=False) + "\n").encode()


class Trial:
    def __init__(self, script, folder, save):
        folder.mkdir()
        self.file, self.record = folder / "本机输入.jsonl", folder / "回放"
        self.file.touch(exist_ok=False)
        self.notes, self.stream = [], Queue()
        self.log = (folder / "交互.jsonl").open("x", encoding="utf8")
        self.start = monotonic()
        cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(script), str(self.file)]
        if save:
            cmd.extend(["--save", str(self.record)])
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.reader = Thread(target=self.read, daemon=True)
        self.reader.start()

    def read(self):
        try:
            for raw in self.proc.stdout:
                self.stream.put(raw)
        finally:
            self.stream.put(None)

    def mark(self, what, value):
        entry = [round(monotonic()-self.start, 4), what, value]
        self.log.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self.log.flush()

    def wait(self, kind, token=""):
        end = monotonic() + 6
        while monotonic() < end:
            try:
                raw = self.stream.get(timeout=max(0, end-monotonic()))
            except Empty:
                break
            if raw is None:
                self.stream.put(None)
                if kind == "终止":
                    return
                raise RuntimeError(f"提前结束，未见{kind} {token}")
            line = raw.decode("utf8").rstrip("\r\n")
            self.mark("终端", line)
            if m := NOTE.match(line):
                self.notes.append(m.groups())
                if kind == m[1] and token in m[2]:
                    return m[2]
            elif kind == "已接入" and "已接入" in line:
                return
            elif re.match(r"^\s*(?:已)?收完", line):
                self.notes.append(("收完", line))
        raise TimeoutError(f"未等到{kind} {token}")

    def append(self, data):
        with self.file.open("ab") as f:
            f.write(data)
        self.mark("追加字节", data.decode("utf8"))

    def send(self, text, kind, token=""):
        self.mark("键盘", text)
        self.proc.stdin.write((text + "\n").encode())
        self.proc.stdin.flush()
        if kind:
            return self.wait(kind, token)

    def finish(self):
        try:
            self.mark("键盘", "EOF" if self.proc.poll() is None else "进程已结束后关闭输入")
            try:
                self.proc.stdin.close()
            except BrokenPipeError:
                pass
            try:
                rc = self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired as e:
                raise RuntimeError(f"EOF 后子进程未结束，保留 PID {self.proc.pid}，未强杀") from e
            self.wait("终止")
            self.reader.join(timeout=1)
            self.proc.stdout.close()
            self.mark("退出码", rc)
            return rc
        finally:
            self.log.close()


def live(t):
    t.append(row("a", 7, AM))
    first = t.wait("提醒", AM)
    old = re.match(r"^来信 (R\d+)\b", first)[1]
    t.append(row("b", 1, PM))
    other = re.match(r"^来信 (R\d+)\b", t.wait("提醒", PM))[1]
    assert old != other
    t.send("/停", "偏好", "暂停")
    t.append(row("c", 2, AM) + row("d", 1, QUIET))
    sleep(.45)  # Opportunity to read. The public capture must prove ordering later.
    t.send("/查", "答复", "暂停")
    t.send("/开", "偏好", "恢复")
    listing = t.send("回查来信", "答复")
    assert listing.count(AM) == 2 and PM in listing and QUIET in listing, listing
    t.append(row("a", 6, "旧版撤回"))
    sleep(.45)
    t.send("回查来信 " + old, "答复", AM)
    t.append(row("a", 8, "已撤回"))
    t.wait("更正")
    assert AM not in t.send("回查来信 " + old, "答复")
    t.send("回查来信 " + other, "答复", PM)
    remaining = t.send("查来信 上午", "答复", AM)
    assert old not in re.findall(r"R\d+", remaining)
    t.append(row("last", 1, FINAL))  # immediate EOF
    return old


def verify_live(t, old):
    pushes = [text for kind, text in t.notes if kind == "提醒"]
    assert len(pushes) == 3 and all(body in text for text, body in zip(pushes, (AM, PM, FINAL))), pushes
    notice, = [s for k, s in t.notes if k == "更正"]
    assert re.findall(r"R\d+", notice) == [old] and "@我" not in notice, notice
    rows = [json.loads(s) for s in (t.record / "events.jsonl").read_text("utf8").splitlines()]
    seq = [(r["key"], r["seq"]) for r in rows if r["source"] == "inbox"]
    assert seq == [("a",7), ("b",1), ("c",2), ("d",1), ("a",6), ("a",8), ("last",1)], seq
    values = [r["value"] for r in rows]
    off, on = (i for i,r in enumerate(rows) if r["source"] == "control")
    assert values[off] == "暂停所有提醒" and values[on] == "恢复全部提醒"
    assert [r["key"] for r in rows[off+1:on] if r["source"] == "inbox"] == ["c","d"], "未覆盖静音窗口"
    middle = values[values.index("旧版撤回")+1:values.index("已撤回")]
    assert "回查来信 " + old in middle, "旧版未在核对前入队"


def run(script, folder, name):
    t = Trial(script, folder / name, name == "live")
    try:
        t.wait("已接入")
        assert t.file.stat().st_size == 0 and not t.notes
        if name == "live":
            old = live(t)
        elif name == "exit":
            data = row("e", 1, FINAL)
            t.append(data[:-3])
            sleep(.35)
            t.send("/查", "答复")
            assert not any(k == "提醒" for k, _ in t.notes)
            t.append(data[-3:])
            t.send("退出", None)
            # Keep stdin open until the child has actually handled the exit command.
            t.proc.wait(timeout=6)
            t.mark("进程", "标准输入未关闭时已退出")
        elif name == "bad":
            t.append(b'{"key":"x","seq":1,"value":}\n')
        elif name == "conflict":
            t.append(row("a", 3, AM) + row("a", 3, PM))
        elif name == "format":
            t.send("/查\x00", None)
        else:
            t.append(row("x", 2, AM)[:-3])
    finally:
        rc = t.finish()
    assess(name, t, rc, old if name == "live" else None)
    print(name, "通过，退出码", rc, flush=True)


def assess(name, t, rc, old=None):
    completed = sum(k == "收完" for k, _ in t.notes)
    if name in ("bad","partial"):
        assert rc != 0 and not completed and not any(k == "提醒" for k, _ in t.notes), (rc, t.notes)
    else:
        assert rc == 0 and completed == 1 and t.notes[-1][0] == "收完", (rc, t.notes)
        if name == "live":
            verify_live(t, old)
        elif name in ("conflict", "format"):
            text, = [s for _,s in t.notes]
            conflict = int(name == "conflict")
            assert f"本人输入已接收 0 条，因格式拒绝 {1-conflict} 条。" in text, text
            assert f"来源版本冲突 {conflict} 次。" in text and "替身调用 0 次" in text, text
            assert ("更高版本重发" in text) == bool(conflict), text
            for raw in Path(t.log.name).read_text("utf8").splitlines():
                _, what, line = json.loads(raw)
                if what == "终端":
                    assert AM not in line and PM not in line and "\x00" not in line
        else:
            msg, = [s for k,s in t.notes if k == "提醒"]
            assert FINAL in msg


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("script", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--check-status", action="store_true", help="另核对本人格式拒绝与同版本冲突")
    args = parser.parse_args()
    if not __debug__ or any(str(p).replace("\\","/").startswith("//") for p in (args.script, args.output)):
        raise SystemExit("请使用本地路径，不加 -O")
    if not args.script.is_file() or args.script.name != "follow_inbox.py":
        raise SystemExit("请指定本机 follow_inbox.py")
    args.output.mkdir(exist_ok=False)
    for case in ("live","exit","bad","partial"):
        run(args.script.resolve(), args.output.resolve(), case)
    if args.check_status:
        for case in ("conflict","format"):
            run(args.script.resolve(), args.output.resolve(), case)
