"""One authenticated, serialized host action. No new subscription or SDK receipt."""
from eventlab.topics import TopicAccess

UNKNOWN = "当前读数无法核实。"
PURPOSES = frozenset(("read", "status"))


def show_reading(app, target, *, gate, write):
    """target is a host-bound (source, key, caption). Never pass an incoming row.
    gate must check the accepted snapshot and live grants through synchronous write.
    Serialize owner controls with this action. write returns True only on delivery.
    """
    if target is None:
        return write(UNKNOWN)
    source, key, caption = target
    box = app.source
    if source not in app.status_sources or not app.state.mail_allowed:
        return write(UNKNOWN)
    feed = box.feeds[source]
    try:
        before = feed.read(key)
    except Exception:
        return write(UNKNOWN)
    access = TopicAccess(box.person, source, key, before.version, PURPOSES)
    with gate(access) as allowed:
        if allowed is not True:
            return write(UNKNOWN)
        try:
            row = feed.read(key)
        except Exception:
            return write(UNKNOWN)
        now, pending = box.read_boundary()
        deadline = app.state.read_deadline
        if (row != before or row.value is None or row.state != "open" or row.requires
                or row.finished or box.person in row.completed_by
                or row.participants is not None and box.person not in row.participants
                or now < row.start or row.until is None or now >= row.until
                or not app.state.mail_allowed or deadline is not None and now >= deadline
                or any(e.source == "control" for e in pending)):
            return write(UNKNOWN)
        return write(f"{caption}，当前读数 {row.value}。")


def demo():
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import contextmanager
    import json
    from queue import Queue
    from threading import RLock
    from time import sleep
    from types import MappingProxyType
    from eventlab.hub import EventHub, Feed, Watch
    from eventlab.topics import FocusSession, FocusOwner

    key = "main"
    buttons = {"东厅": ("east", key, "东厅用电功率（千瓦）"),
               "西厅": ("west", key, "西厅用电功率（千瓦）")}
    data, confirmed, rights = {}, {}, {}
    lock, replies, pushes = RLock(), Queue(), []

    def bind(source):
        def permit(person, k, version, purpose):
            pair = source, k
            return (person == "visitor" and version == data[pair]["version"]
                    and purpose in rights[pair])
        return Feed(lambda k: data[source, k], permit)

    box = EventHub("visitor", {s: bind(s) for s in ("east", "west")},
                   public_rules=("east",), watches={"east": Watch(">=", 80, buttons["东厅"][2])})

    @contextmanager
    def gate(access):
        # The trusted host replaces whole immutable rows. Changes share this lock.
        with lock:
            pair = access.source, access.key
            row = data.get(pair)
            feed = box.feeds[access.source]
            yield (row is not None and confirmed.get(pair) is row
                   and row["version"] == access.version and access.person == box.person
                   and all(feed.permit(access.person, access.key, access.version, p) is True
                           for p in access.purposes))

    def receive(note):
        (pushes.append if note.kind == "push" else replies.put)(note.text)
        return True

    app = FocusSession(box, status_sources=("east", "west"), topic_gate=gate,
                       receiver=receive, on_chat_limit="report")
    owner = FocusOwner(box)

    def log(**fields):
        print(json.dumps(fields, ensure_ascii=False))

    def update(version, value, **fields):
        pair = "east", key
        with lock:
            row = MappingProxyType(dict(version=version, value=value,
                                        until=fields.pop("until", 60000), **fields))
            data[pair] = row
        # Never hold a host lock while admitting a source event.
        result, = box.port("east").notify(key)
        with lock:
            if data[pair] is row and not result.issue and result.status != "unresolved":
                confirmed[pair] = row
        log(version=version, intake=result.status, issue=result.issue)

    def query(case, label, expected, handoff=gate):
        writes = []
        ok = show_reading(app, buttons.get(label), gate=handoff,
                          write=lambda text: writes.append(text) is None)
        log(case=case, selected=label, writes=writes)
        assert ok is True and writes == [expected]

    def ask(seq, text):
        owner.submit(seq, text)
        answer = replies.get(timeout=3)
        log(sdk=text, received=answer)
        return answer

    @contextmanager
    def switched(access):
        update(2, 32.75)
        with gate(access) as ok:
            yield ok

    east, west = ("east", key), ("west", key)
    rights[east] = rights[west] = PURPOSES
    # One already validated, read-only source. It has no stream or Watch.
    data[west] = confirmed[west] = MappingProxyType(dict(version=1, value=92.5, until=60000))
    with ThreadPoolExecutor(1) as pool:
        runner = pool.submit(app.run, None, max_calls=0)
        try:
            update(1, 41.25)
            settings = ask(1, "监测设置")
            direct = ask(2, "查设备 东厅")
            assert "80" in settings and "41.25" not in settings + direct
            query("watched", "东厅", "东厅用电功率（千瓦），当前读数 41.25。")
            query("read_only", "西厅", "西厅用电功率（千瓦），当前读数 92.5。")
            for purpose in ("read", "status"):
                with lock:
                    rights[east] = {purpose}
                query(purpose + "_alone", "东厅", UNKNOWN)
            query("other_still_ok", "西厅", "西厅用电功率（千瓦），当前读数 92.5。")
            with lock:
                rights[east] = PURPOSES
            query("replaced_before_write", "东厅", UNKNOWN, switched)
            query("fresh", "东厅", "东厅用电功率（千瓦），当前读数 32.75。")
            update(2, 37.5)
            query("conflict", "东厅", UNKNOWN)
            update(3, 38.5, state="cancelled")
            query("cancelled", "东厅", UNKNOWN)
            update(4, 35.5, until=box.clock() + 25)
            sleep(.05)
            query("expired", "东厅", UNKNOWN)
            assert ask(3, "监测设置") == settings
        finally:
            box.close()
        runner.result(timeout=3)
    assert not pushes and tuple(box.watches) == ("east",) and not app.topics
    log(pushes=pushes, watches=list(box.watches), follows=len(app.topics))


if __name__ == "__main__":
    demo()
