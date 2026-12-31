"""Check a real subprocess feed and trusted keyboard without real private data."""
from pathlib import Path
from queue import Queue, Empty
from threading import Thread
import subprocess
import sys
from time import monotonic


def exercise(rerun=False):
    records = []
    pipe = Queue()
    command = [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).with_name("local_jobs.py")), "--allow-once"]
    if rerun:
        command.append("--rerun")
    child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, encoding="utf8")
    def receive():
        for line in child.stdout:
            pipe.put(line.strip())
        pipe.put(None)

    reader = Thread(target=receive, daemon=True)
    reader.start()
    def until(contains):
        until_at = monotonic() + 15
        while True:
            try:
                line = pipe.get(timeout=max(0, until_at-monotonic()))
            except Empty:
                raise AssertionError((contains, records)) from None
            if line is None:
                assert contains is None, (contains, records)
                return
            records.append(line)
            if contains is not None and contains in line:
                return line

    def send(line, expected):
        child.stdin.write(line+"\n")
        child.stdin.flush()
        return until(expected)
    try:
        until("单查已开放")
        if rerun:
            send("关注 jobs「失败」", "已关注。")
            send("开始校验", "开始接收本机")
            assert "失败" in send("关注设置", "本次关注")
            assert "exit=1" in until("[syntax] 失败")
            assert "F1 已失效" in until("已完成")
            send("F1", "未读取正文")
            send("退出", None)
            assert child.wait(timeout=4) == 0
            assert sum("关注更正" in s for s in records) == 1
            assert sum("关注待核" in s for s in records) == 1
            assert sum("exit=1" in s for s in records) == 1
            assert "模型请求 0 次" in records[-1]
            return records
        send("关注 jobs「exit=1」", "已关注。")
        send("开始校验", "开始接收本机")
        assert "exit=1" in send("关注设置", "本次关注")
        until("#2 exit=1")
        send("/停", "暂停所有提醒")
        send("F1", "未读取正文")
        assert "只查一次" in send("只查一次来信 F1", "#2 exit=1")
        send("F1", "未读取正文")
        if not any("来源已结束" in x for x in records):
            until("来源已结束")
        send("开始校验", "未重复启动")
        send("退出", None)
        assert child.wait(timeout=4) == 0
        assert len([x for x in records if "#2 exit=1" in x]) == 2
        assert sum("关注待核" in x for x in records) == 1
        assert all("#1 exit" not in x and "#3 exit" not in x for x in records)
        assert "模型请求 0 次" in records[-1]
    finally:
        child.stdin.close()
        if child.poll() is None:
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)
        reader.join(2)
        child.stdout.close()
    return records


if __name__ == "__main__":
    for item in exercise("--rerun" in sys.argv):
        print(item)
