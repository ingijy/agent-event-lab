"""Run on Python 3.10+ with the installed SDK. One trusted producer and one stable item."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict
from queue import Queue
from threading import RLock

from eventlab.hub import EventHub, Feed
from eventlab.topics import FocusOwner, FocusSession


class Snapshot:
    def __init__(self):
        self.lock, self.last, self.disputed = RLock(), None, 0
        self.offline()
        self.feed = Feed(self.get, self.allowed)

    def offline(self):
        with self.lock:
            self.ready, self.rights = False, frozenset()

    def get(self, key):
        with self.lock:
            if self.ready and key == "proof":
                v, state, text = self.last
                return dict(version=v, state=state, text=text)

    def allowed(self, who, key, rev, purpose):
        with self.lock:
            return (self.ready and who == "reader" and key == "proof"
                    and self.last[0] == rev and purpose in self.rights)

    @contextmanager
    def gate(self, access):
        with self.lock:
            yield access.source == "atlas" and all(
                self.allowed(access.person, access.key, access.version, p) for p in access.purposes)

    def sync(self, port, db, rights):
        self.offline()
        if db is None:
            return  # Coalesce wakeups. Re-read the committed row on reconnect.
        if db.in_transaction:
            raise ValueError("commit first")
        row = db.execute("SELECT rev, phase, body FROM plates WHERE item='proof'").fetchone()
        with self.lock:
            if not row or (self.last and row[0] < self.last[0]):
                raise ValueError("missing or older snapshot")
            if self.last and row[0] == self.last[0] and row != self.last:
                self.disputed = row[0]
            if row[0] <= self.disputed:
                raise ValueError("a higher revision is required")
            self.last, self.rights, self.ready = row, frozenset(rights), True
        result, = port.notify("proof")
        if result.issue and result.issue != "unknown_audience":
            raise RuntimeError(result.issue)


def demo():
    url = "file:plate_demo?mode=memory&cache=shared"
    writer = sqlite3.connect(url, uri=True)
    writer.execute("CREATE TABLE plates(item TEXT PRIMARY KEY, rev INTEGER, phase TEXT, body TEXT)")
    full = ("read", "push", "status", "invalidate")
    source, receipts = Snapshot(), Queue()
    box = EventHub("reader", {"atlas": source.feed})
    me, port = FocusOwner(box), box.port("atlas")
    reader = None

    def receive(note):
        receipts.put(note)
        return True

    def expect(kind, ref=None, word=""):
        note = receipts.get(timeout=2)
        print(json.dumps(asdict(note), ensure_ascii=False))
        assert note.kind == kind and getattr(note, "reference", None) == ref and word in note.text
        if kind == "notice" or getattr(note, "status", "") in ("unavailable", "cancelled"):
            assert "粉蓝" not in note.text and "朱红" not in note.text
        return note

    def disconnect():
        nonlocal reader
        if reader:
            source.offline()
            reader.close()
            reader = None

    def publish(rev, body, rights=full):
        nonlocal reader
        disconnect()
        with writer:
            writer.execute("INSERT OR REPLACE INTO plates VALUES ('proof',?,?,?)",
                           (rev, "cancelled" if body is None else "open", body or ""))
        reader = sqlite3.connect(url, uri=True)
        source.sync(port, reader, rights)

    old = "MX-24 粉蓝"
    app = FocusSession(box, receiver=receive, topic_gate=source.gate, topic_outcomes=("atlas",))
    with ThreadPoolExecutor(1) as pool:
        run = pool.submit(app.run, None, max_calls=0)
        try:
            me.follow(1, "atlas", "MX-24")
            expect("notice", word="已关注")
            publish(1, old)
            expect("push", "F1", old)
            disconnect()
            source.sync(port, None, full)
            me.work(2, "F1")
            expect("notice", word="未读取")
            publish(1, old)
            me.work(3, "F1")
            expect("answer", "F1", old)
            for seq, body in ((4, "MX-24 朱红"), (5, old)):
                try:
                    publish(1, body)
                except ValueError as exc:
                    assert "higher revision" in str(exc)
                else:
                    raise AssertionError("a disputed revision was accepted")
                me.work(seq, "F1")
                expect("notice", word="未读取")
            publish(2, old)
            assert expect("push", "F2", old).previous == "F1"
            me.work(6, "F1")
            expect("notice", word="未读取")
            publish(3, None)
            assert expect("push", "F2", "已取消").status == "cancelled"
            me.work(7, "F2")
            expect("notice", word="未读取")
            publish(4, old)
            expect("push", "F3", old)
            publish(5, None, ("invalidate",))
            hidden = expect("push", "F3", "无法核实")
            assert hidden.status == "unavailable" and "取消" not in hidden.text
            publish(6, old, ("read",))
            me.work(8, "查看关注")
            expect("answer", "F4", old)
            publish(6, old, ("push",))
            me.work(9, "F4")
            expect("notice", word="未读取")
            publish(7, "MX-24 朱红", ("push",))
            me.work(10, "查看关注")
            expect("notice", word="没有可核对")
        finally:
            disconnect()
            writer.close()
            box.close()
        report = run.result()
    assert receipts.empty() and report["calls"] == 0
    print(json.dumps(report))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("keep assertions enabled")
    demo()
