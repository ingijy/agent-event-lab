"""At the keyboard, never send the next choice before the terminal has written it."""
import json
import re
import sys
from pathlib import Path
from queue import Queue
from threading import Thread
from subprocess import Popen, PIPE, STDOUT
from time import monotonic_ns


def exercise(program, run_start=False):
    timezero = monotonic_ns()
    q = Queue()
    tape = []

    def elapsed():
        return (monotonic_ns() - timezero) // 1_000_000

    def drain(stream):
        try:
            for row in stream:
                q.put((elapsed(), row.rstrip("\r\n")))
        finally:
            q.put((elapsed(), None))

    def send(line):
        tape.append([elapsed(), "in", line])
        proc.stdin.write(line + "\n")
        proc.stdin.flush()

    def receive(pattern):
        for _ in range(60):
            at, row = q.get(timeout=10)
            if row is None:
                raise ValueError("early end", tape[-3:])
            tape.append([at, "out", row])
            if re.search(pattern, row):
                return row
        raise ValueError("unexpected amount of output")

    command = [sys.executable, "-I", "-B", "-u", "-X", "utf8", str(program)]
    if run_start:
        command.append("--preview")
    with Popen(command, stdin=PIPE, stdout=PIPE, stderr=STDOUT, text=True, encoding="utf-8") as proc:
        reader = Thread(target=drain, args=(proc.stdout,))
        reader.start()
        try:
            receive(r"可以随时输入。")
            send("/来一批")
            receive(r"提醒 .*@我 第1批")
            send("/查")
            receive(r"答复 .+已开启")
            receive(r"预览 .*夜宵已到")
            send("群聊预览先看星轨")
            menu = receive(r"可输入 先看 \d+。")
            send(re.search(r"先看 \d+", menu)[0])
            receive(r"为含「星轨」的近期节选优先留一处")
            send("/来一批")
            receive(r"提醒 .*@我 第2批")
            receive(r"预览 .*夜宵已到")
            send("/来一批")
            receive(r"提醒 .*@我 第3批")
            send("群聊预览先看「月面」")
            receive(r"为含「月面」的近期节选优先留一处")
            send("/查")
            receive(r"答复 .*优先词是「月面」")
            receive(r"预览 .*夜宵已到")
            send("取消群聊预览优先")
            receive(r"已清除群聊预览优先词")
            send("/来一批")
            receive(r"提醒 .*@我 第4批")
            send("退出")
            proc.stdin.close()
            receive(r"已结束。模型调用 0 次。")
        finally:
            if not proc.stdin.closed:
                proc.stdin.close()
            proc.wait(timeout=15)
            reader.join(timeout=2)
    assert proc.returncode == 0 and not reader.is_alive()
    result = dict(tape=tape, code=proc.returncode, via="start" if run_start else "desk")
    result.update(score(tape))
    return result


def score(tape):
    rows = [(i, t, text) for i, (t, kind, text) in enumerate(tape) if kind == "out" and " ms " in text]
    pushes = [(i, t, text) for i, t, text in rows if " 提醒 " in text]
    previews = [(i, t, text) for i, t, text in rows if " 预览 " in text]
    asks = [(i, t) for i, (t, kind, line) in enumerate(tape) if kind == "in" and line == "/查"]
    replied = [(i, t) for i, t, text in rows if " 答复 " in text]
    assert len(previews) == len(pushes) == 4 and len(asks) == len(replied) == 2
    for n, ((i, _, line), (j, _, sample)) in enumerate(zip(pushes, previews), 1):
        assert i < j and f"@我 第{n}批" in line and "夜宵已到" in sample
        target = "星轨" if n == 2 else "月面" if n == 3 else None
        for word in ("星轨", "月面"):
            assert (word in sample) == (word == target)
        if target:
            assert "第 1 条" in sample and f"「{target}，" in sample
    for j, b in enumerate((0, 2)):
        assert pushes[b][0] < asks[j][0] < replied[j][0] < previews[b][0]
    return dict(prompts=1, pushes=len(pushes), previews=len(previews),
                response_ms=[b[1]-a[1] for a, b in zip(asks, replied)])


if __name__ == "__main__":
    from importlib.metadata import version
    root = Path(__file__).resolve().parent
    assert sys.flags.isolated and sys.dont_write_bytecode and __debug__
    if sys.argv[1:] not in ([], ["--entry"]):
        raise SystemExit("python -I -B -X utf8 preview/terminal.py [--entry]")
    live = bool(sys.argv[1:])
    report = exercise(root.parent / "start.py" if live else root / "desk.py", live)
    print(json.dumps(dict(version=version("agent-event-lab"), **report), ensure_ascii=False))
