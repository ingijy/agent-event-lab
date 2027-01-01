"""暂停普通邮件后，独立获准的本机校验仍能提醒。仅用内置样本，不读取个人数据。"""
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

from eventlab.mailboxes import Mailboxes
from eventlab.owner import OwnerInput
from eventlab.session import Session, terminal


def validate(data):
    # 固定命令、内存输入。超时或启动失败直接报错，不伪造退出码。
    return subprocess.run(
        [sys.executable, "-I", "-B", "-S", "-X", "utf8", "-m", "json.tool"],
        input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3,
        cwd=Path(__file__).resolve().parent,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode


def demo(write=terminal):
    # 本次会话只绑定一位已核实的本人。每个检查的每个版本单独授权。
    grants = {("manifest", 1): {"read", "status", "push"},
              ("manifest", 2): {"invalidate"},
              ("private", 1): {"read", "push"}}  # 缺少 status
    current, codes, decisions, receipts = {}, [], [], Queue()

    def allow(key, seq, uses):
        ok = current.get(key) == seq and uses <= grants.get((key, seq), set())
        decisions.append((key, seq, sorted(uses), ok))
        return ok

    def receive(note):
        if write(note) is not True:
            return False
        receipts.put(note)
        return True

    def mail(key, seq, use):
        return key in ("first", "second") and seq == 1 and use in ("read", "push")

    box = Mailboxes({"desk": mail}, explicit_recipients=True,
                    terminals={"jobs": ("交接清单格式检查", allow)})
    app = Session(box, track_mail=True, receiver=receive)
    letters, jobs = box.mailbox("desk"), box.terminal("jobs")

    def check(key, seq, data):
        code = validate(data)
        codes.append(code)
        current[key] = seq  # 只在上次实收后切换版本，排队时不持锁
        jobs.post(key, seq, code)

    def expect(kind, text):
        note = receipts.get(timeout=4)
        if note.kind != kind or text not in note.text:
            raise RuntimeError("实收与预期不符，请核对来源和权限")
        return note

    with ThreadPoolExecutor(1) as worker:
        running = worker.submit(app.run, None, max_calls=0)
        try:
            letters.post("first", 1, "请核对交接时间。", direct=True)
            expect("push", "交接时间")
            OwnerInput(box).post(1, "暂停邮件提醒")
            expect("control", "来信提醒已暂停")
            letters.post("second", 1, "请核对车次。", direct=True)
            check("manifest", 1, b'{"part":')
            alert = expect("push", "交接清单格式检查")
            check("manifest", 2, b'{"part":2}')
            correction = expect("push", "失效")
            if not alert.reference or correction.reference != alert.reference:
                raise RuntimeError("更正没有关联到原提醒")
            check("private", 1, b'{"count":}')
        finally:
            box.close()
        report = running.result()
    if not receipts.empty() or not any(k == "private" and not ok for k, _, _, ok in decisions):
        raise RuntimeError("请核对被拒检查和多余提醒")
    return report, codes, decisions


if __name__ == "__main__":
    result, _, _ = demo()
    print(f"接收器确认 {result['visible']} 条，模型调用 {result['calls']} 次。")
