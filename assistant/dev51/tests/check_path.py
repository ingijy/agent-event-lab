"""One existing synthetic line and an immediate exit. No model, timer or file writes."""
from hashlib import sha256
from pathlib import Path
import json
import runpy
import subprocess
import sys

here = Path(__file__).resolve().parent
entry = Path(sys.argv[1]).resolve() if len(sys.argv)>1 else here.parent/"examples/follow_inbox.py"
reader = entry.with_name("inbox_file.py")
sample = str(here/"sample.jsonl")
bad = sample + "/"
text = "松枝压纹卡"
InboxFile = runpy.run_path(str(reader))["InboxFile"]
try:
    InboxFile(bad)
except ValueError as e:
    print("直接传原字符串，已拒绝", str(e))
else:
    raise SystemExit("路径原样传入后未拒绝，需重新检查读取器约定")
for path in (entry, reader):
    print(path.name, sha256(path.read_bytes()).hexdigest())


def run(name):
    p = subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", str(entry), name],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        stdout, _ = p.communicate("退出\n".encode(), timeout=6)
    except subprocess.TimeoutExpired:
        raise SystemExit(f"进程 {p.pid} 未及时结束，未强杀") from None
    terminal = stdout.decode()
    print(json.dumps({"arg":name[len(str(here))+1:], "exit":p.returncode,
                      "terminal":terminal.splitlines()},ensure_ascii=False))
    return p.returncode, terminal


ok, good = run(sample)
if ok or good.count(text)!=1 or "替身调用 0 次" not in good:
    raise SystemExit("正常文件对照未成立")
code, problem = run(bad)
if not code or text in problem or "收完 " in problem or "已接入" in problem:
    raise SystemExit("未通过，尾随目录分隔符应在读取前拒绝")
print("通过，正常路径可收，误加目录分隔符的路径被拒绝。")
