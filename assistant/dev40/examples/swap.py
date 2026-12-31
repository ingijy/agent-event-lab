"""仅本机 Windows。用两张合成图验证 OCR、逐行收件及新公告。"""
import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
from queue import Queue
import subprocess as sp
import sys
from time import sleep
from eventlab.feeds import parse_board
from eventlab.ingress import LiveInbox
from eventlab.session import Source, Session
from eventlab.windows_board import read_board


def read_synthetic(gate):
    if sys.platform != "win32" or gate not in ("SOUTH", "NORTH"):
        raise ValueError("限 Windows 本机的两张合成图")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = Path(__file__).resolve().with_name("synthetic.ps1")
    proc = sp.run([str(shell), "-NoProfile", "-NonInteractive", "-File", str(script), "-Gate", gate],
                  stdin=sp.DEVNULL, capture_output=True, timeout=20, creationflags=sp.CREATE_NO_WINDOW)
    if proc.returncode == 3:
        raise RuntimeError("本机没有可用的 zh-Hans-CN 识别组件")
    proc.check_returncode()
    data = json.loads(proc.stdout.decode("utf-8-sig"))
    if data["language"] != "zh-Hans-CN":
        raise ValueError("识别语言不符")
    png = base64.b64decode(data.pop("png"), validate=True)
    data["sha256"] = hashlib.sha256(png).hexdigest()
    # 只将识别文字交给现成解析器。图在本轮开始时已确定，识别耗时不改变发布时间。
    return parse_board(data["text"], spaced=True, captured=0), data, png


def run(gate, *, late=False):
    box, acks, lines = LiveInbox(), Queue(), []
    calendar, office = Source(box, "screen"), Source(box, "organizer")

    def receive(note):
        lines.append(asdict(note))
        acks.put(note)
        return True

    def wait_for(kind):
        for _ in range(10):
            note = acks.get(timeout=4)
            if note.kind == kind:
                return note.text
        raise RuntimeError("缺少预期实收行")

    def correct():
        posted = office.post("gate", 1, "西门")
        if posted.issued <= 0 or "西门" not in wait_for("push"):
            raise RuntimeError("未收到新公告")
        return posted

    def ask(seq):
        box.post("chat", "reader", seq, "现在去哪个门？")
        return wait_for("answer")

    with ThreadPoolExecutor(max_workers=2) as pool:
        worker = pool.submit(Session(box, receiver=receive).run, model=None, max_calls=0)
        try:
            reading = pool.submit(read_synthetic, gate)
            if late:
                # 等真实时钟跨过截图的第 0 毫秒，再送公告。
                if box.clock() == 0:
                    sleep(0.003)
                changed = correct()
            event, receipt, png = reading.result()
            image = calendar.post(event.key, event.seq, event.value, issued=event.issued)
            if not late:
                wait_for("push")
                ask(1)
                changed = correct()
            ask(2)
        finally:
            box.close()
        result = worker.result()
    first = {"SOUTH": "南门", "NORTH": "北门"}[gate]
    expected = ["西门"] if late else [first, "西门"]
    for kind in ("push", "answer"):
        got = [line["text"] for line in lines if line["kind"] == kind]
        places = [{p for p in ("南门", "北门", "西门", "东门") if p in t} for t in got]
        if places != [{p} for p in expected]:
            raise RuntimeError((gate, late, kind, got))
    if image.issued != 0 or (late and image.at <= changed.at):
        raise RuntimeError("未形成约定的先后顺序")
    if image.value != first or image.seq != 8 or result["calls"]:
        raise RuntimeError("识别结果或调用数异常")
    return dict(ocr=receipt, screen=asdict(image), organizer=asdict(changed),
                received=lines, counts=result), png


if __name__ == "__main__":
    print("内置图", read_board().value)
    for gate, late in (("SOUTH", False), ("NORTH", False), ("NORTH", True)):
        evidence, _ = run(gate, late=late)
        print("公告先到" if late else "日历先到", evidence["ocr"]["text"])
        for line in evidence["received"]:
            print(line["at"], line["label"], line["text"])
