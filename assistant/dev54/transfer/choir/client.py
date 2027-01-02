"""一个合唱团、一个声部。领队用同一键盘先查缺员，后查超员。"""
import json
from threading import Event, Thread
from time import monotonic, sleep


def main():
    started = monotonic()
    rows, reads, writes, steps, errors = {}, set(), [], [], []
    received = Event()
    stage = "导入"

    def ms():
        return round((monotonic() - started) * 1000)

    def read(key):
        row = rows.get(key)
        if row:
            reads.add(row["rev"])
        return row

    def permit(person, key, rev, purpose):
        return (person == "u" and key in rows and rows[key]["rev"] == rev
                and purpose in {"read", "push", "invalidate"})

    def write(note):
        writes.append(dict(ms=ms(), kind=note.kind, text=note.text))
        received.set()
        return True

    def consume():
        try:
            app.run(None, max_calls=0)
        except Exception as exc:
            errors.append([stage, "run", repr(exc)])
            received.set()

    def step(label, data, want):
        nonlocal stage
        stage = label
        first = len(writes)
        received.clear()
        record = dict(step=label, ms=ms(), input=data, want=want, first=first)
        steps.append(record)
        if isinstance(data, str):
            app.owner.submit(int(label[1:]), data)
        else:
            rev, present, planned = data
            rows["alto"] = dict(rev=rev, leaders=["u"], present=present, planned=planned, phase="live")
            port.notify("alto")
        if want:
            received.wait(2)
        sleep(0.35)
        record["count"] = len(writes) - first
        if record["count"] != int(bool(want)):
            errors.append([label, "写出条数", record["count"]])
        if not isinstance(data, str) and rev not in reads:
            errors.append([label, "未观察到读取该版本"])
        if not worker.is_alive() or (isinstance(data, str) and not record["count"]):
            raise RuntimeError("消费线程已退出或未收到本人回执")

    try:
        from eventlab.conditions import Columns
        from eventlab.hub import Feed, EventHub
        from eventlab.integrated import IntegratedSession

        stage = "接线"
        feed = Feed(read, permit, compare=Columns("合唱排练", "到场人数", "编排人数", "人"),
                    columns={"version": "rev", "participants": "leaders", "first": "present",
                             "second": "planned", "state": "phase"},
                    states={"live": "open", "done": "done", "void": "cancelled", "lost": "unverified"})
        hub = EventHub("u", {"choir": feed})
        port = hub.port("choir")
        app = IntegratedSession(hub, receiver=write, work="local", window=100)
        worker = Thread(target=consume, daemon=True)
        worker.start()
        try:
            step("k1", "对照 choir 到场人数小于编排人数时提醒我", "设置")
            step("v1", (1, 9, 12), "缺员")
            step("v2", (2, 10, 12), None)
            step("v3", (3, 12, 12), "更正")
            step("v4", (4, 11, 12), "缺员")
            step("v5", (5, 13, 12), "更正")
            step("k2", "对照 choir 编排人数 < 到场人数", "设置")
            step("v6", (6, 9, 12), None)
            step("v7", (7, 13, 12), "超员")
            step("v8", (8, 13, 11), None)
            step("v9", (9, 11, 11), "更正")
            step("v10", (10, 12, 11), "超员")
        finally:
            hub.close()
            worker.join(2)
            if worker.is_alive():
                errors.append(["close", "消费线程未及时返回"])
            if steps and len(writes) > steps[-1]["first"] + steps[-1].get("count", 0):
                errors.append(["close", "有额外写出"])
    except Exception as exc:
        errors.append([stage, repr(exc)])
    print(json.dumps(dict(steps=steps, reads=sorted(reads), writes=writes, errors=errors),
                     ensure_ascii=False, default=str))
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
