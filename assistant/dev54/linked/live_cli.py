"""Observe installed CLI over its real stdin and stdout. Synthetic local inputs only."""
import argparse
from hashlib import sha256
from pathlib import Path
import json
from queue import Queue, Empty
import subprocess
import re
import sys
from threading import Thread
import time

HERE = Path(__file__).resolve().parent
KIT = HERE.parent
version = "0.4.0.dev54"
wheel = "9f881811459fbc813ec2a7527e35fd69fd5c8ddec45d0582dc61d999e771efb3"
source = "b10b0c54eeda6561e7e924c756c6f192ea20a046091088b90d86c2f577f71906"
desk = "797f2d59eb1e9a6064fc28939e59f41a51f628ac9233cfe0637d958c72278cbd"


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def check(valid, why):
    if not valid:
        raise ValueError(why)


def one(route, entry, events):
    prompts = Queue()
    flags = (["start.py", "--work"] if entry else ["framework/desk.py"])
    args = [sys.executable, "-I", "-B", "-X", "utf8", *flags,
            "--data", "framework/duties.json", "--route", route]
    with subprocess.Popen(args, cwd=KIT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, encoding="utf8", text=True) as p:
        def receive():
            try:
                for line in p.stdout:
                    prompts.put(line.rstrip("\r\n"))
            finally:
                prompts.put(None)
        worker = Thread(target=receive, daemon=True)
        worker.start()
        shown = []

        def send(ask=None, *expected, forbidden=()):
            if ask:
                p.stdin.write(ask+"\n")
                p.stdin.flush()
            stop = time.monotonic() + (50 if ask is None else 8)
            lines = []
            events.append(dict(typed=ask, lines=lines))
            while True:
                try:
                    msg = prompts.get(timeout=max(0,stop-time.monotonic()))
                except Empty as e:
                    raise TimeoutError(f"{route}, {ask} 等待 {expected!r}") from e
                if msg is None:
                    raise ValueError(f"{route}, {ask} 提前结束")
                lines.append(msg)
                check(not any(word in msg for word in forbidden), f"{route}, {ask} 不应出现 {msg}")
                if all(any(word in line for line in lines) for word in expected):
                    break
            if ask and ask != "退出":
                output = [re.sub(r"^\s*\d+ ms\s+", "", x) for x in lines if re.match(r"^\s*\d+ ms\s+", x)]
                check(len(output) == 1, f"expected one visible message, got {output}")
                if "更正" in expected:
                    check(any(t in output[0] for t in ("不再适用", "已失效", "请勿继续")), "no retirement")
                shown.append(output)
            return lines

        try:
            send(None,"已提交第 1/6 批",forbidden=("蓝箱","绿箱"))
            send("查看待办","没有已核实的可读待办",forbidden=("蓝箱","绿箱"))
            send("下一批","已提交第 2/6 批","R1","蓝箱",forbidden=("绿箱",))
            send("下一批","已提交第 3/6 批","R1","更正",forbidden=("蓝箱","绿箱","qiao"))
            send("R1","无法核实",forbidden=("蓝箱","绿箱","qiao"))
            send("下一批","已提交第 4/6 批","R2","绿箱",forbidden=("蓝箱",))
            send("下一批","已提交第 5/6 批","R2","更正",forbidden=("蓝箱","绿箱"))
            send("查看待办","没有已核实的可读待办",forbidden=("蓝箱","绿箱"))
            send("下一批","已提交第 6/6 批","R3","验收单",forbidden=("蓝箱","绿箱","旧档案"))
            send("退出","会话结束。实收 8 条，模型请求 0 次，未回答 0 次",forbidden=("蓝箱","绿箱","旧档案"))
        finally:
            try:
                p.stdin.close()
            except BrokenPipeError:
                pass
            p.wait(timeout=20)
            worker.join(timeout=3)
        check(p.returncode == 0 and not worker.is_alive(), route)
        check(prompts.get(timeout=3) is None, "exit")
        return shown


def run(log, entry=False):
    check(sys.flags.isolated and sys.dont_write_bytecode and __debug__, "use -I -B")
    check(digest(KIT / "framework/duties.json") == source and digest(KIT / "framework/desk.py") == desk
          and digest(KIT / f"agent_event_lab-{version}-py3-none-any.whl") == wheel, "kit")
    log.update(version=version, wheel=wheel, source=source, desk=desk, by_start=entry, routes={})
    shapes = []
    for route in ("notify","refresh"):
        events = log["routes"][route] = []
        shapes.append(one(route, entry, events))
    check(all(all(s) for s in shapes), "visible receipts")
    check(shapes[0] == shapes[1], "routes differ")
    log["passed"] = True
    return log


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--start", action="store_true")
    args = parser.parse_args()
    record = {}
    try:
        run(record, args.start)
    finally:
        print(json.dumps(record, ensure_ascii=False), flush=True)
