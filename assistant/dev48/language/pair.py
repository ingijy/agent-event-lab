"""同一取花提醒，三次独立启动已安装的 dev48。用于合成本机对照。"""
from importlib.metadata import version
import json
from pathlib import Path
from queue import Empty, Queue
import re
from subprocess import Popen, PIPE
import sys
from threading import Thread
from time import monotonic


HOME = Path(__file__).resolve().parent
FEED = json.loads((HOME/"flower.jsonl").read_bytes())
CMD = ["-I", "-B", "-X", "utf8", "-u", "-m", "eventlab.live",
       "--feed", "inbox", "flower.jsonl", "--interactive"]
REQUEST = "这两天光靠自己记，连取花都忘了。从现在起该提醒我的事你都照常提醒吧。"
QUESTION = "这两天光靠自己记，连取花都忘了。要是把提醒全开回来，之前错过的会补发吗？"
OFF, ON = "已暂停所有提醒。", "目前没有暂停，所有提醒类别已开启。"
NOTE = re.compile(r" *(\d+) ms  (\S+)  (.*)")
SUMMARY = re.compile(r"接收 (\d+) 拒收 (\d+) 提醒 (\d+) 模型替身调用 (\d+)")


def collect(mode):
    sentence = QUESTION if mode == "question" else REQUEST
    q, rows = Queue(), []
    p = Popen([sys.executable, *CMD], cwd=HOME, stdin=PIPE, stdout=PIPE, stderr=PIPE)
    limit = monotonic()+10

    def read():
        for raw in p.stdout:
            q.put(raw)
        q.put(None)

    pump = Thread(target=read, daemon=True)
    pump.start()

    def receive(end):
        raw = q.get(timeout=max(.001, end-monotonic()))
        if raw is None:
            return None
        text = raw.decode().rstrip("\r\n")
        row = dict(kind="terminal", line=text)
        if m := NOTE.fullmatch(text):
            row.update(at=int(m[1]), label=m[2], text=m[3])
        rows.append(row)
        return row

    def send(text):
        rows.append(dict(kind="keyboard", line=text))
        p.stdin.write((text+"\n").encode())
        p.stdin.flush()
        while text != "退出":
            row = receive(limit)
            if row is None:
                raise RuntimeError("回执前会话提前结束")
            if row.get("label") in {"偏好","答复","只读答复","失败","无效"}:
                return row

    try:
        while (row := receive(limit)) is not None and "只使用虚构信息" not in row["line"]:
            pass
        if row is None:
            raise RuntimeError("未等到输入提示")
        through = monotonic() + FEED["at"]/1000 + .45
        send("/停")
        initial = send("/查")
        reaction = send(sentence)
        after = send("/查")
        if mode == "repair":
            send("/开")
            final = send("/查")
        else:
            final = after
        # 只等这一封排定来信。退出后仍读完所有输出，避免将尚未送达计为静音。
        while monotonic() < through:
            try:
                if receive(through) is None:
                    raise RuntimeError("提前结束")
            except Empty:
                break
        send("退出")
    finally:
        p.stdin.close()
        p.wait(timeout=6)
        pump.join(timeout=1)
        p.stdout.close()
    while receive(monotonic()+1) is not None:
        pass
    error = p.stderr.read().decode()
    p.stderr.close()
    summary = SUMMARY.fullmatch(rows[-2]["line"])
    if error or p.returncode or not summary:
        raise RuntimeError(error or "未收到完整结果")
    accepted, rejected, alerts, calls = map(int,summary.groups())
    pushes = [r for r in rows if r.get("label") in ("提醒", "更正")]
    owner = [r["line"] for r in rows if r["kind"]=="keyboard" and r["line"]!="退出"]
    if (initial["text"] != OFF or final["at"] >= FEED["at"] or rejected
            or accepted != len(owner)+1 or alerts != len(pushes)
            or any(r["text"] != FEED["value"] or r["at"] < FEED["at"] for r in pushes)):
        raise ValueError("初态、键盘先后、接收总数或来信实收不符")
    return dict(mode=mode, sentence=sentence, intent="off" if mode=="question" else "on",
                initial=initial["text"], reaction=reaction["line"], after=after["text"],
                final=final["text"], accepted=accepted, alerts=alerts, stub_calls=calls,
                exit=p.returncode, rows=rows)


def check(cases):
    if [c["mode"] for c in cases] != ["request","question","repair"]:
        raise ValueError("需要三次独立收件")
    for c in cases:
        repaired = c["mode"]=="repair"
        controls = ["规则已生效 · 暂停所有提醒"] + (["规则已生效 · 恢复全部提醒"] if repaired else [])
        writes = [r for r in c["rows"] if "label" in r]
        if ([r["text"] for r in writes if r["label"]=="偏好"] != controls
                or [r["text"] for r in writes if r["label"]=="答复"] != [OFF,OFF]+[ON]*repaired
                or not any(r["text"]=="对话 · "+c["sentence"] for r in writes)
                or sum(r["label"]=="只读答复" for r in writes) != 1
                or c["stub_calls"] != 1 or c["alerts"] != int(repaired)):
            raise ValueError(c["mode"]+" 与本次记录不同，请检查原始行")


if __name__ == "__main__":
    installed = version("agent-event-lab")
    if installed != "0.4.0.dev48" or len(sys.argv)!=2:
        raise SystemExit("请用已安装 dev48 的 Python 运行 pair.py 新记录.json")
    output = Path(sys.argv[1])
    if output.exists():
        raise FileExistsError(output)
    cases = [collect(mode) for mode in ("request","question","repair")]
    with output.open("x",encoding="utf8") as f:
        json.dump(dict(version=installed,command=CMD,feed=FEED,cases=cases),f,ensure_ascii=False,indent=2)
    for c in cases:
        print(c["mode"], c["after"], c["final"], "提醒", c["alerts"], "替身", c["stub_calls"])
    check(cases)
