"""Black-box check of a dev51 follow_inbox.py. Only synthetic inputs are used."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep


ONLY = "只提醒直接提到我的消息"
PAUSE = "接下来3秒，暂停所有提醒"
REQUEST = "只查一次来信 校样"
FIRST = "@我 校样交给小田"
OTHER = "@我 校样交给小周"
REASSIGNED = "@小孙 校样交给小何"
SECOND = "@我 纸张送去七号库"
NEW = "@我 样书送去二号库"
NOTE = re.compile(r"^\s*(\d+)\s+ms\s+(\S+)\s+(.*)$")


class Trial:
    def __init__(self, proc, file):
        self.proc, self.file = proc, file
        self.stream = Queue()
        self.lines, self.expected = [], []
        self.seq = 0

    def read(self):
        try:
            for line in self.proc.stdout:
                self.lines.append(line.rstrip("\r\n"))
                self.stream.put(self.lines[-1])
        finally:
            self.stream.put(None)

    def wait(self, label, token=""):
        end = monotonic() + 8
        while monotonic() < end:
            try:
                line = self.stream.get(timeout=max(0, end - monotonic()))
            except Empty:
                break
            if line is None:
                raise RuntimeError(f"提前结束，未收到 {label} {token}")
            if label == "已接入" and line.startswith(label):
                return
            m = NOTE.match(line)
            if m and m[2] == label:
                assert token in m[3], (label, token, line)
                return m[3]
        raise TimeoutError(f"未收到 {label} {token}")

    def send(self, text, token, label="答复"):
        self.seq += 1
        value = "现在的提醒设置是什么？" if text == "/查" else text
        self.expected.append(("control" if label == "偏好" else "chat", "manual", self.seq, value))
        self.proc.stdin.write(text + "\n")
        self.proc.stdin.flush()
        return self.wait(label, token)

    def append(self, key, seq, value):
        self.expected.append(("inbox", key, seq, value))
        with self.file.open("a", encoding="utf8", newline="\n") as dest:
            print(json.dumps(dict(key=key, seq=seq, value=value), ensure_ascii=False), file=dest)


@contextmanager
def launch(script, folder, enabled, source):
    folder.mkdir()
    file = folder / "合成来信.jsonl"
    file.touch(exist_ok=False)
    cmd = [sys.executable, "-I", "-B", "-X", "utf8"]
    if source:
        # A developer may explicitly point at a trusted local source tree.
        cmd += ["-S", "-c", "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));"
                "sys.argv.pop(0);runpy.run_path(sys.argv[0],run_name='__main__')", str(source)]
    cmd += [str(script), str(file), "--save", str(folder / "回放")]
    if enabled:
        cmd.append("--allow-once")
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, encoding="utf8",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        trial = Trial(proc, file)
        reader = Thread(target=trial.read, daemon=True)
        reader.start()
        try:
            trial.wait("已接入")
            yield trial
        finally:
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()  # Only this test's own foreground child.
                proc.wait(timeout=5)
                raise
            finally:
                reader.join(timeout=3)
                with (folder / "终端.txt").open("x", encoding="utf8") as log:
                    print(*trial.lines, sep="\n", file=log)
            assert not reader.is_alive() and proc.returncode == 0, proc.returncode


def exercise(t, enabled):
    t.send(ONLY, ONLY, "偏好")
    ack = t.send(PAUSE, "暂停所有提醒", "偏好")
    started = monotonic()
    t.append("letter", 1, FIRST)
    # Same key, revision and exact text as the upcoming trusted owner turn.
    t.append("manual", 5, REQUEST)
    before = t.send("/查", "已暂停所有提醒")
    t.send("查来信 校样", "未读取正文")
    t.send(REQUEST, FIRST if enabled else "未读取正文")
    if enabled:
        t.send("刚才那封有更新吗？", "未读取正文")
        t.append("extra", 1, OTHER)
        t.send(REQUEST, "未读取正文")  # two matching originals
        t.append("extra", 2, "已撤回")
        t.append("letter", 2, REASSIGNED)
        t.append("letter", 1, FIRST)  # stale retry must not revive it
        t.send(REQUEST, "未读取正文")
        t.append("paper", 1, SECOND)
        result = t.send("只查一次来信 纸张", SECOND)
        reference = re.search(r"来信 (R\d+)\b", result)[1]
    assert t.send("/查", "已暂停所有提醒") == before, "临时范围或截止时间变了"
    if enabled:
        sleep(max(0, started + 3.15 - monotonic()))
        t.send("/查", ONLY)
        # No owner input to drive these two reads. The poller must deliver both.
        t.append("paper", 2, "已改派")
        notice = t.wait("更正", reference)
        assert re.findall(r"R\d+", notice) == [reference]
        t.append("book", 1, NEW)
        t.wait("提醒", NEW)
    deadline = int(re.search(r"第 (\d+) 毫秒结束", before)[1])
    assert ack == f"规则已生效（至 {deadline} ms） · 暂停所有提醒"
    return deadline


def verify(t, folder, enabled, deadline):
    record = folder / "回放"
    events = [json.loads(line) for line in (record / "events.jsonl").read_text("utf8").splitlines()]
    info = json.loads((record / "observed.json").read_text("utf8"))
    assert info["track_mail"] is True and info["allow_once"] is enabled
    assert [(e["source"], e["key"], e["seq"], e["value"]) for e in events] == t.expected
    owner = [i for i, e in enumerate(events, 1)
             if e["source"] == "chat" and e["value"].startswith("只查一次来信 ")]
    assert info["owner_reads"] == (owner if enabled else [])
    assert events[1]["at"] + 3000 == deadline
    assert events[-4 if enabled else -1]["at"] < deadline
    if enabled:
        assert events[-3]["at"] >= deadline
    observed = [(int(m[1]), m[2], m[3]) for line in t.lines if (m := NOTE.match(line))]
    assert observed == [(w["at"], w["label"], w["text"]) for w in info["terminal"]]
    assert info["summary"]["calls"] == 0
    assert sum(label == "答复" for _, label, _ in observed) == t.seq - 2
    assert [label for _, label, _ in observed if label in ("更正", "提醒")] == (
        ["更正", "提醒"] if enabled else [])
    for body in (FIRST, OTHER, REASSIGNED, SECOND, NEW):
        expected = int(enabled and body in (FIRST, SECOND, NEW))
        assert sum(line.count(body) for line in t.lines) == expected, body
    assert t.lines[-1].startswith("收完") and "本机合成回放已核对" in t.lines[-2]
    print(folder.name, f"通过，{len(events)} 条受理，{len(observed)} 行收件，暂停至第 {deadline} 毫秒")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("script", type=Path, help="随包 examples/follow_inbox.py")
    cli.add_argument("output", type=Path, help="尚不存在的本机证据目录")
    cli.add_argument("--source", type=Path, help="可选，改用含 eventlab 的可信本机开发目录")
    args = cli.parse_args()
    if not __debug__ or any(str(p).replace("\\", "/").startswith("//")
                            for p in (args.script, args.output, args.source) if p):
        cli.error("请使用本机路径，不加 -O")
    if args.script.name != "follow_inbox.py" or not args.script.is_file():
        cli.error("请指定本机 follow_inbox.py")
    if args.source and not (args.source / "eventlab" / "session.py").is_file():
        cli.error("请指定包含 eventlab 的可信本机开发目录")
    args.output.mkdir(exist_ok=False)
    for active, name in ((False, "默认关闭"), (True, "显式启用")):
        target = args.output.resolve() / name
        with launch(args.script.resolve(), target, active, args.source) as trial:
            until = exercise(trial, active)
        verify(trial, target, active, until)
