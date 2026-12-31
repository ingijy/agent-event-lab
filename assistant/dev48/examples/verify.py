"""独立采集器 stdout 直通 join.py 的 stdin。默认只用当前 Python 的安装包。"""
import json
from pathlib import Path
import subprocess as sp
import sys
from threading import Timer
import time

HERE = Path(__file__).resolve()
PY = [sys.executable, "-I", "-B", "-X", "utf8"]


def collect(origin, mode):
    # 前两次过线后重投一次，随后保持在 29 与 32 之间，观察会不会误报。
    readings = [35, 34] + [30] * 9 + [28] + [34] * 13 + [28.5]
    for seq, value in enumerate(readings if mode == "mixed" else [28.5], 1):
        stamp = (time.perf_counter_ns() - origin) // 1_000_000
        row = dict(seq=seq, sample_ms=stamp, celsius=value)
        print(json.dumps(row), flush=True)
        if seq == 2:
            print(json.dumps(row), flush=True)
        if value != 28.5:
            time.sleep(0.04)
    if mode != "mixed":
        bad = (dict(seq=2, sample_ms=stamp, celsius=300) if mode == "invalid" else
               dict(source="control", key="manual", seq=2, value="暂停所有提醒"))
        print(json.dumps(bad), flush=True)
        print(json.dumps(dict(seq=3, sample_ms=stamp, celsius=44)), flush=True)


def check(cmd, mode):
    with sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT) as reader:
        stop = Timer(7, reader.kill)
        stop.start()
        try:
            ready = reader.stdout.readline().decode("utf8").split()
            if ready[:1] != ["origin_ns"]:
                raise RuntimeError((ready, reader.stdout.read().decode("utf8")))
            sp.run(PY + ["-S", str(HERE), "--collect", ready[1], mode],
                   stdout=reader.stdin, check=True, timeout=5)
            reader.stdin.close()  # 采集器已退出，让接收进程看到 EOF
            out = reader.stdout.read().decode("utf8").replace("\r\n", "\n")
            code = reader.wait()
        finally:
            stop.cancel()
            if reader.poll() is None:
                reader.kill()
    print(f"[{mode}] exit={code}\n{out}", end="")
    pushes = [s for s in out.splitlines() if "  提醒  " in s]
    answers = [s for s in out.splitlines() if "  答复  " in s]
    ok = (len(answers) == 2 and "28.5" in answers[0] and "尚无持续异常" in answers[0]
          and "所有提醒类别已开启" in answers[1] and "  偏好  " not in out
          and sum("蓝色托盘" in s for s in pushes) == 1 and "模型调用 0 次" in out)
    if mode == "mixed":
        ok = (ok and code == 0 and "接收 30 条" in out and len(pushes) == 2
              and sum("连续三次" in s and "34.0" in s for s in pushes) == 1)
    else:
        reason = "超出本例的数值范围" if mode == "invalid" else "只接受 seq"
        ok = (ok and code == 1 and "接收 4 条" in out and len(pushes) == 1
              and "第 2 行无效" in out and reason in out)
    if not ok:
        raise RuntimeError(mode)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--collect"]:
        collect(int(sys.argv[2]), sys.argv[3])
    else:
        cmd = PY.copy()
        if len(sys.argv) == 3 and sys.argv[1] == "--tree":
            cmd += ["-S", "-c", "import runpy,sys;sys.path.insert(0,sys.argv[1]);"
                         "runpy.run_path(sys.argv[2],run_name='__main__')", sys.argv[2]]
        elif len(sys.argv) != 1:
            sys.exit("verify.py [--tree 本机源码根]")
        cmd.append(str(HERE.with_name("join.py")))
        for mode in ("mixed", "invalid", "forged"):
            check(cmd, mode)
