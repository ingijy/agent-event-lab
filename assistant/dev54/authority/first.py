"""Read an explicitly linked local prerequisite on the first task notification.
A new session for each case makes it easy to see what the host must supply.
"""
from threading import Lock
from eventlab.hub import EventHub, Feed
from eventlab.session import Session


def first(state, permit, method):
    # In this example, immutable snapshots only. In a live host, replace the
    # entire snapshot under the same short lock, release it, then notify.
    ready = {"press2": dict(version=4, state=state)}
    queue = {"sheet8": dict(version=9, participants="me", text="二号机已校准，请核对本次打样。",
                            requires=[("bench", "press2")])}
    fence = Lock()
    receipts = []

    def display(note):
        # A bounded, synchronous local write to the example's display.
        receipts.append(note.text)
        return True

    def office(person, key, version, purpose):
        return (person, key, version) == ("me", "sheet8", 9) and purpose in {"push", "read", "invalidate"}

    def status(person, key, version, purpose):
        return permit and (person, key, version, purpose) == ("me", "press2", 4, "status")

    # Map only these two columns, even if they already use the canonical names.
    source_status = Feed(ready.get, status, columns={"version": "version", "state": "state"})
    hub = EventHub("me", {"office": Feed(queue.get, office), "bench": source_status},
                   status_links=[("office", "bench")])
    app = Session(hub, work="local", track_mail=True, mail_commit=lambda: fence,
                  receiver=display, window=20)
    source = hub.port("office")
    admission = source.notify("sheet8") if method == "notify" else source.refresh(["sheet8"])
    hub.close()
    metrics = app.run(None, max_calls=0)
    assert metrics["calls"] == 0 and metrics["visible"] == len(receipts)
    print(method, state, "允许核实状态" if permit else "没有状态权限",
          "｜", " ".join(receipts) if receipts else "未发提醒",
          "｜", " ".join(r.issue for r in admission if r.issue))
    return receipts


if __name__ == "__main__":
    for state, permit in (("done", True), ("open", True), ("done", False)):
        a = first(state, permit, "notify")
        b = first(state, permit, "refresh")
        assert a == b and len(a) == int(state == "done" and permit)
        if a:
            assert "二号机" in a[0]
