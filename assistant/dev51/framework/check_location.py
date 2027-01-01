"""两厅照度。安装随包 SDK 后用 python -I -B -X utf8 check_location.py 运行。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from queue import Queue
from threading import RLock

from eventlab.facts import Feed, Watch
from eventlab.hub import EventHub
from eventlab.topics import FocusOwner, FocusSession


def trial(case):
    rows = {"silk": dict(version=1, value=317), "clay": dict(version=1, value=842)}
    access = {k: {"read", "status"} for k in rows}
    lock, received, writes, checks = RLock(), Queue(), [], []

    def current(key):
        with lock:
            return rows[key]

    def permit(person, key, version, purpose):
        with lock:
            return (person == "visitor" and key in rows and rows[key]["version"] == version
                    and purpose in access[key])

    @contextmanager
    def gate(request):
        with lock:
            if case == "drop_status" and request.key == "silk":
                # 确定性模拟，首次核权后、最后一次同步核验前撤回状态许可。
                access["silk"].discard("status")
            ok = (request.source == "gallery" and request.purposes == {"read", "status"}
                  and all(permit(request.person, request.key, request.version, p)
                          for p in request.purposes))
            checks.append((request.key, request.version, ok))
            yield ok  # 权限和版本稳定到同步写出完成。

    def receive(note):
        writes.append((note.origin, note.kind, note.label, note.text))
        received.put(note)
        return True

    caption = "照度（勒克斯）"
    box = EventHub("visitor", {"gallery": Feed(current, permit)},
                   watches={"gallery": Watch(">", 1200, caption)})
    app = FocusSession(box, receiver=receive, topic_gate=gate, status_sources=("gallery",),
                       readings=(("gallery", "silk", "织锦厅 · " + caption),
                                 ("gallery", "clay", "陶器厅 · " + caption)))
    first, second = FocusOwner(box, "front"), FocusOwner(box, "side")
    port = box.port("gallery")
    port.notify("silk")
    port.refresh(["clay"])

    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(app.run, model=None, max_calls=0)
        try:
            first.submit(1, "照度是多少？")
            menu = received.get(timeout=3)
            with lock:
                if case == "drop_read":
                    access["silk"].remove("read")
                elif case in ("update", "withdraw"):
                    rows["silk"] = dict(version=2, value=509,
                                        state="cancelled" if case == "withdraw" else "open")
            if case == "update":
                port.refresh(["silk"])
            if case == "withdraw":
                port.notify("silk")
            if case == "window":
                second.submit(1, "织锦厅")
                received.get(timeout=3)
            first.submit(2, "织锦厅")
            received.get(timeout=3)
        finally:
            box.close()
            task.result(timeout=3)

    print(json.dumps(dict(case=case, writes=writes, gates=checks), ensure_ascii=False), flush=True)
    assert "位置名" in menu.text and "织锦厅" in menu.text and "陶器厅" in menu.text
    assert not any(str(n) in menu.text for n in (317, 509, 842))
    if case in ("normal", "update"):
        rev, value = (1, "317") if case == "normal" else (2, "509")
        assert len(writes) == 2 and checks == [("silk", rev, True)]
        origin, kind, label, text = writes[-1]
        assert origin == ("front", 2) and kind == "answer" and "织锦厅" in text and value in text
        assert "842" not in text and (rev == 1 or "317" not in text)
    else:
        # 撤回记录时权限可以保留。即便身份核验通过，已撤回的版本仍不得写出读数。
        assert all(key == "silk" for key, _, _ in checks)
        if case != "withdraw":
            assert not any(ok for _, _, ok in checks)
        assert len(writes) == (3 if case == "window" else 2)
        for _, kind, _, text in writes[1:]:
            assert kind == "notice" and not any(str(n) in text for n in (317, 509, 842))
            # 换窗口可能重新显示 M1 候选编号，绝不能出现测值或指向另一台。
            payload = text.replace("M1", "") if case == "window" else text
            assert not any(c.isdigit() for c in payload) and "陶器厅" not in text
        if case == "drop_status":
            assert checks == [("silk", 1, False)]
        if case == "window":
            assert not checks and [w[0] for w in writes[1:]] == [("side", 1), ("front", 2)]


if __name__ == "__main__":
    for name in ("normal", "drop_read", "drop_status", "window", "update", "withdraw"):
        trial(name)
