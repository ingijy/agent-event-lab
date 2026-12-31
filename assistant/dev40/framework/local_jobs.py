"""A bounded, live dev40 host. Only its keyboard is the owner."""
import runpy
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, Lock
from types import MappingProxyType

from eventlab.hub import EventHub, Feed
from eventlab.topics import FocusOwner, FocusSession


def checks(stop, interval=2.5):
    """The host chooses whether the attempts supersede each other. Neither output nor input becomes a command."""
    for data in (b'{"part":1}', b'{"part":', b'{"part":3}'):
        if stop.wait(interval):
            return
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-S", "-X", "utf8", "-m", "json.tool"],
            input=data, cwd=Path(__file__).resolve().parent, timeout=3,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        yield result.returncode


def serve(source, purposes=("read", "push"), *, allow_once=False, rerun=False):
    """The host owns immutable job records, fixed grants and the only trusted keyboard."""
    rights, rows, stop = frozenset(purposes), {}, Event()
    stdout = Lock()

    def write(text):
        with stdout:
            print(text.rstrip(), flush=True)

    def receive(note):
        write(note.line())
        return True

    def permit(who, key, version, purpose):
        return who == "reader" and key in rows and version == 1 and purpose in rights

    options = dict(receiver=receive, work="local", urgent_on_ready=True, allow_once=allow_once, on_chat_limit="report")
    if rerun:
        adapter = runpy.run_path(str(Path(__file__).with_name("check_feed.py")))["CheckFeed"]
        check = adapter("reader", {"syntax": rights}, source="jobs")
        box = EventHub("reader", {"jobs": check.feed})
        finished = check.bind(box, "syntax")
        app = FocusSession(box, topic_gate=check.gate, topic_outcomes=("jobs",), **options)
    else:
        feed = Feed(rows.get, permit, columns={"version": "version", "text": "text"})
        box = EventHub("reader", {"jobs": feed})
        port = box.port("jobs")
        app = FocusSession(box, **options)
    me = FocusOwner(box)

    def produce():
        try:
            for i, code in enumerate(source(stop), 1):
                if stop.is_set():
                    return
                if type(code) is not int:
                    raise TypeError("需要退出码")
                if rerun:
                    finished(i, code)
                    continue
                key = f"job{i}"
                rows[key] = MappingProxyType(dict(version=1, text=f"json.tool #{i} exit={code}"))
                for result in port.notify(key):
                    if result.issue and result.issue != "unknown_audience":
                        raise RuntimeError(result.issue)
            if not stop.is_set():
                write("来源已结束。仍可核对本次记录，输入 退出 可离开。")
        except Exception:
            write("来源中断，后续记录可能缺失。")
            raise

    write("本机会用 json.tool 校验三份自带数据。只接收这三次的退出码，不读取个人文件。")
    if rerun:
        write("这三次属于同一项检查。先输入 关注 jobs「失败」 。正常退出后会更正旧的失败提醒。/开 时最多核对一项已显示的旧号，不补播暂停期间的正文。")
    else:
        write("先输入 关注 jobs「exit=1」 只看出错，或 关注 jobs「json.tool」 逐项核对。")
    write("看到已关注后，输入 开始校验。运行期间可以输入 关注设置、查看关注、/停、/开、/查 或 退出。")
    if allow_once:
        write("单查已开放。全局暂停后，只查一次来信 F1 可核对第一份提醒的当前原件。")
    with ThreadPoolExecutor(2) as pool:
        consumer = pool.submit(app.run, None, max_calls=0)
        worker = None
        try:
            seq = 0
            for line in sys.stdin:
                if consumer.done():
                    consumer.result()
                    break
                text = line.strip()
                if text == "退出":
                    break
                if text == "开始校验":
                    if worker is None:
                        write("开始接收本机校验结果。")
                        worker = pool.submit(produce)
                    else:
                        write("本轮只运行一次，未重复启动。")
                    continue
                if not text:
                    continue
                seq += 1
                try:
                    if me.submit(seq, text) is None:
                        write("这次输入没有进入队列，请核对设置。")
                except ValueError as error:
                    write(f"未接收。{error}")
        finally:
            stop.set()
            try:
                if worker is not None:
                    worker.result()
            finally:
                box.close()
        return consumer.result()


if __name__ == "__main__":
    import argparse
    import importlib.metadata
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--allow-once",action="store_true")
    parser.add_argument("--rerun", action="store_true")
    args = parser.parse_args()
    if importlib.metadata.version("agent-event-lab") != "0.4.0.dev40":
        raise SystemExit("请使用试用包安装的 Python")
    # This built-in demo grants all four uses for its own synthetic check.
    grants = ("read", "push", "invalidate", "status") if args.rerun else ("read", "push")
    report = serve(checks, grants, allow_once=args.allow_once, rerun=args.rerun)
    print(f"会话结束。实收 {report['visible']} 条，模型请求 {report['calls']} 次。")
