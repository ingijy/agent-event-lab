"""One private terminal, one session. Try receiver.py or receiver.py --reject."""
import argparse
from concurrent.futures import Future, ThreadPoolExecutor
import sys
from threading import Event

from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.session import OwnerInput, Session, Written


FIRST = "请把借来的画架送回美术教室。"
URGENT = "请立即到北门接应送展车辆。"


def display(text):
    """Write a full line to the user's local terminal before signalling readiness."""
    line = text + "\n"
    if sys.stdout.write(line) != len(line):
        raise OSError("本机终端没有写完整行")
    sys.stdout.flush()


def demo(reject=False):
    studio = {"easel": Assignment(1, "me", "active", FIRST, push=True, read=True)}
    gate = {"van": Assignment(1, "me", "active", URGENT, push=True, read=True, urgent=True)}
    inbox = AssignmentInbox("me", {"studio": studio.get, "gate": gate.get})
    owner = OwnerInput(inbox)
    confirmation = Future()  # This example has just one write with a second acknowledgement.
    first_written, answered, urgent_written = Event(), Event(), Event()
    writes = []

    def receive(note):
        # A queue submission or a promise to display later cannot replace this write.
        display(f"本地 · {note.label}  {note.text}")
        writes.append(note.kind)
        if note.kind == "push" and FIRST in note.text:
            if first_written.is_set():
                raise RuntimeError("首件重复写出")
            first_written.set()
            return Written(confirmation)

        # These messages require only the local write. Check the outstanding
        # first receipt on the session thread, before accepting the next write.
        if note.kind == "answer" and note.origin == ("manual", 1) and "所有提醒类别已开启" in note.text:
            signal = answered
        elif note.kind == "push" and URGENT in note.text:
            signal = urgent_written
        else:
            return True  # Includes the owner's local question echo.
        if confirmation.done() or session.confirmation_status()["pending"] != 1:
            raise RuntimeError("未能在首件待确认期间完成演示")
        signal.set()
        return True

    session = Session(inbox, receiver=receive, track_mail=True, urgent_on_ready=True,
                      confirmation_timeout_ms=10000)

    def wait_for(signal, label):
        if not signal.wait(3):
            if consumer.done():
                consumer.result()  # Propagate the actual session error.
            raise TimeoutError("未观察到" + label)

    with ThreadPoolExecutor(max_workers=1) as pool:
        consumer = pool.submit(session.run, None, max_calls=0)
        try:
            inbox.tasks("studio").notify("easel", timeout=0)
            wait_for(first_written, "首件写出")
            display("首件已写到本机，外层仍待确认。本人输入 /查。")
            owner.post(1, "/查", timeout=0)
            wait_for(answered, "本人答复")
            display("首件仍待确认。北门发来一件急件。")
            inbox.tasks("gate").notify("van", timeout=0)
            wait_for(urgent_written, "北门急件")
            display("模拟外层拒绝首件。" if reject else "模拟外层确认首件。")
            confirmation.set_result(not reject)
        finally:
            if not confirmation.done():
                confirmation.cancel()
            inbox.close()

        try:
            report = consumer.result(timeout=3)
        except OSError as exc:
            if not reject or type(exc) is not OSError or session.confirmation_status()["failed"] != 1:
                raise
            display(f"会话失败。{exc}。首件已在本机显示，不重发。")
            report = session.summary()
        else:
            if reject:
                raise RuntimeError("外层拒绝后会话却正常结束")

    status = session.confirmation_status()
    if (status["pending"] or status["failed"] != int(reject)
            or status["confirmed"] + status["failed"] != len(writes)
            or report["calls"] or report["alerts"] != 2-int(reject) or report["answers"] != 1):
        raise RuntimeError("本地写出和最终确认数不一致")
    display(f"本地显示 {len(writes)} 条，含问题回显 {writes.count('chat')} 条。"
            f"已确认 {status['confirmed']} 条，失败 {status['failed']} 条，待确认 {status['pending']} 条。")
    display(f"已确认的主动提醒 {report['alerts']} 条，查询答复 {report['answers']} 条。")
    return 2 if reject else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="本机已写出，外层确认稍后返回。")
    parser.add_argument("--reject", action="store_true", help="让外层拒绝首件，预期退出码为 2")
    raise SystemExit(demo(parser.parse_args().reject))
