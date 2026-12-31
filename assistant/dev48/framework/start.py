"""在装好 dev48 的 Python 中运行。所有身份、授权和事项都是本地样例。"""
from concurrent.futures import ThreadPoolExecutor
from queue import Empty, Queue
from time import monotonic

from eventlab.hub import EventHub, Feed
from eventlab.session import OwnerInput, Session


def main():
    rows = {
        "a": dict(version=1, text="核对蓝盒标签", participants=["lin"], completed_by=[]),
        "b": dict(version=1, text="登记白袋编号", participants=["lin"], completed_by=[]),
    }
    grants = {("lin", k): {"read", "push", "invalidate"} for k in rows}

    def permit(person, key, version, purpose):
        return (key in rows and rows[key]["version"] == version
                and purpose in grants.get((person, key), ()))

    box = EventHub("lin", {"desk": Feed(rows.get, permit)})
    port = box.port("desk")                  # 来源只能报件号
    owner = OwnerInput(box, "front")         # 只给已登录的本人窗口
    receipts = Queue()

    def receive(note):
        if note.origin is not None and note.origin[0] != owner.key:
            return False
        print(note.origin or "本人会话", note.kind, note.label, note.text, flush=True)
        receipts.put(note)                   # 同步写出后才通知等待方
        return True

    def wait_for(origin, kind, *refs):
        missing = set(refs)
        end = monotonic() + 4
        while monotonic() < end:
            try:
                note = receipts.get(timeout=max(0, end - monotonic()))
            except Empty:
                break
            if note.origin != origin or note.kind != kind:
                continue                     # 回显也有 origin，不能算作答案
            missing.discard(getattr(note, "reference", None))
            if not missing:
                return note
        raise TimeoutError(f"未收齐 {origin} {kind}，尚缺 {sorted(missing)}")

    app = Session(box, receiver=receive, track_mail=True, work="local", urgent_on_ready=True)
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(app.run, None, max_calls=0)
        try:
            port.notify("a")
            a = wait_for(None, "push").reference
            port.notify("b")
            b = wait_for(None, "push").reference

            owner.work(1, "查看待办")
            wait_for((owner.key, 1), "answer", a, b)
            owner.post(2, "查来信 蓝盒")
            wait_for((owner.key, 2), "answer")

            rows["a"] = dict(rows["a"], version=2, completed_by=["lin"])
            port.notify("a")
            wait_for(None, "push", a)

            grants["lin", "b"] = {"invalidate"}  # 只撤读和推送，原件不变
            port.notify("b")
            wait_for(None, "push", b)
            owner.work(3, b)
            wait_for((owner.key, 3), "notice")
        finally:
            box.close()
            running.result(timeout=4)


if __name__ == "__main__":
    main()
