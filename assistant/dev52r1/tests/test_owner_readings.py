"""Exercise the real keyboard, current source and synchronous write boundary."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict
from itertools import count
import unittest
from queue import Queue
from threading import RLock
from time import sleep

from eventlab.hub import EventHub, Feed, Watch
from eventlab.readings import Reading
from eventlab.topics import FocusOwner, FocusSession


def exercise():
    lock, queue, turns = RLock(), Queue(), count(1)
    rows, writes, seen = {}, [], []
    rights = {"read", "status"}
    current, held, hook = "setup", None, None

    def bind(source):
        def get(key):
            seen.append(source)
            if current == "lookup_failed":
                raise LookupError("never print the source error")
            return rows[source, key]

        def permit(who, key, version, purpose):
            return (who == "self" and rows[source, key]["version"] == version
                    and purpose in rights)

        return Feed(get, permit)

    names = ("east", "west", "count")
    box = EventHub("self", {s: bind(s) for s in names}, device_watches=("east", "west"),
                   watches={s: Watch(">", 900, "预警阈值") for s in names})
    owner = FocusOwner(box)

    @contextmanager
    def gate(access):
        nonlocal held, hook
        if hook:
            action, hook = hook, None
            action()
        with lock:
            feed = box.feeds[access.source]
            assert access.purposes == {"read", "status"}
            held = [access.source, access.version]
            try:
                yield all(feed.permit(access.person, access.key, access.version, p)
                          for p in access.purposes)
            finally:
                held = None

    def receive(note):
        writes.append(dict(case=current, gate=held, message=asdict(note)))
        queue.put(note)
        return True

    targets = (Reading("east", "sensor", "照度（勒克斯）"),
               Reading("west", "sensor", "照度（勒克斯）"),
               ("count", "sensor", "排队人数（人）"),
               Reading("east", None, "本区照度"))

    app = FocusSession(box, receiver=receive, status_sources=names, topic_gate=gate,
                       conversation=True, on_chat_limit="report", readings=targets)

    def publish(source, version, value, *, key="sensor", **extra):
        with lock:
            rows[source, key] = dict(version=version, value=value, **extra)
        box.port(source).notify(key)

    def query(name, selector, expect=None, *, before=None, no_read=False):
        nonlocal current, hook
        current, hook = name, before
        seen.clear()
        n = next(turns)
        owner.submit(n, selector)
        note = queue.get(timeout=3)
        assert note.origin == (owner.key, n), (name, note)
        if no_read:
            assert not seen, (name, seen)
        if expect is not None:
            assert expect in note.text, (name, note)
            if note.kind == "answer":
                assert writes[-1]["gate"] and len(set(seen)) == 1
        else:
            assert note.kind == "notice" and note.text == "当前读数无法核实。", (name, note)

    def control(text):
        nonlocal current
        current = text
        owner.post(next(turns), text)
        assert queue.get(timeout=3).kind == "control"

    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(app.run, None, max_calls=0)
        try:
            rows["east", "sensor"] = dict(version=1, value=143.5, until=60000)
            query("not_submitted", "M4", no_read=True)
            query("not_submitted_exact", "M1", no_read=True)
            publish("east", 1, 143.5, until=60000)
            publish("west", 1, 817.75, until=60000, participants=["other"])
            publish("count", 1, 5)
            query("unique_key", "M4", "当前读数 143.5")
            query("menu", "查读数", "M3", no_read=True)
            query("duplicate", "照度多少？", "M2", no_read=True)
            query("candidate", "照度（勒克斯）多少？", "M2", no_read=True)
            query("other_person", "M2")
            query("recent", "排队人数现在有多少？", "最近上报 5")
            control("暂停邮件提醒")
            query("mail_muted", "查读数 1", "当前读数 143.5")
            control("只提醒设备异常")
            query("device", "M1", "当前读数 143.5")
            query("other_scope", "M3", no_read=True)
            control("/停")
            query("global_off", "M1", no_read=True)
            control("/开")
            app.status_sources = frozenset(("east",))
            query("disabled", "M2", no_read=True)
            query("no_rebinding", "照度多少？", "M1", no_read=True)
            app.status_sources = frozenset(names)
            query("lost_status", "M1", before=lambda: rights.remove("status"))
            rights.clear()
            rights.add("status")
            query("lost_read", "M1")
            rights.add("read")
            query("lookup_failed", "M1")
            query("changed", "M1", before=lambda: publish("east", 2, 204.25, until=60000))
            query("updated", "M1", "当前读数 204.25")
            query("reassigned", "M1", before=lambda: rows["east", "sensor"].update(participants=["other"]))
            publish("east", 2, 281.25, until=60000)
            query("conflict", "M1")
            publish("east", 3, 76, state="cancelled")
            query("cancelled", "M1")
            publish("east", 4, True)
            query("bad_number", "M1")
            due = box.clock() + 120
            publish("east", 5, 85, until=due)
            query("expired_before_write", "M1", before=lambda: sleep(max(0, due+2-box.clock())/1000))
            publish("east", 6, 0, until=60000)
            query("zero", "M1", "当前读数 0。")
            query("second_at_gate", "M4",
                  before=lambda: publish("east", 1, 832, key="second", participants=["other"]))
            query("two_keys", "M4", no_read=True)
            publish("east", 2, 832, key="second", state="cancelled")
            query("retired_second", "M4", no_read=True)
            query("explicit_still_ok", "M1", "当前读数 0。")
            query("queued_stop", "M1", before=lambda: owner.post(next(turns), "/停"))
            assert queue.get(timeout=3).kind == "control"
            control("/开")
            app._topic_gate = None
            query("no_gate", "M1", no_read=True)
        finally:
            box.close()
        result = task.result(timeout=3)
    assert result["calls"] == result["alerts"] == 0 and not app.topics
    assert all("817.75" not in r["message"]["text"] for r in writes)
    assert all(r["gate"] for r in writes if r["message"]["kind"] == "answer")
    return writes


class AuthorizedReading(unittest.TestCase):
    def test_live_gate(self):
        writes = exercise()
        self.assertTrue(any("未达到告警条件" in r["message"]["text"] for r in writes))
        self.assertTrue(all("当前读数" not in r["message"]["text"] or r["gate"]
                            for r in writes if r["message"]["kind"] == "answer"))


if __name__ == "__main__":
    unittest.main()
