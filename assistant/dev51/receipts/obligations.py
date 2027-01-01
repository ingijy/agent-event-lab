"""Receipt test with a deterministic application clock. Never accepts answer keys."""
from collections import deque
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
import json

SPACING = 220


def history(path):
    source = json.loads(path.read_bytes())
    assert type(source) is list
    assert len(source) == len({s["id"] for s in source})
    for story in source:
        assert isinstance(story["id"], str) and story["steps"]
        for item in story["steps"]:
            assert set(item) == {"state", "text", "assignee", "read", "push", "invalidate"}
    return source


def through_sdk(steps, route):
    from eventlab.assignments import Assignment, AssignmentInbox
    from eventlab.session import Session
    from eventlab import replay

    class Inbox(AssignmentInbox):
        now = 0

        def clock(self):
            return self.now

        def pause(self, active, deadline):
            assert not active
            if self.due(self.now):
                return
            if future and (deadline is None or future[0][0] <= deadline):
                self.now, revision, data = future.popleft()
                if data is None:
                    self.close()
                    return
                current["job"] = Assignment(revision=revision, **data)
                if route == "notify":
                    port.notify("job")
                else:
                    assert route == "refresh"
                    port.refresh(["job"])
            elif deadline is not None:
                assert deadline > self.now
                self.now = deadline
            else:
                raise AssertionError("time stalled")

    future = deque((n * SPACING, n + 1, data) for n, data in enumerate(steps))
    future.append((len(steps) * SPACING, None, None))
    current = {}
    box = Inbox("me", {"site": current.get})
    port = box.tasks("site")
    received = []

    def accept(note):
        received.append(dict(asdict(note), written=box.clock()))
        return True

    app = Session(box, method="rule_first", window=100, capture=True,
                  track_mail=True, receiver=accept, on_chat_limit="report")
    result = app.run(None, max_calls=0)
    assert result == replay.verify(*replay.snapshot(app))
    assert result["calls"] == 0 and not future
    return received


def simple(steps):
    # Only one task. Keep the last message that was actually written.
    number, ref, told = 0, None, None
    received = []
    for i, now in enumerate(steps):
        at = i * SPACING
        live = now["state"] == "active" and now["assignee"] == "me"
        gone = (now["state"] in ("cancelled", "done") or
                now["state"] == "active" and now["assignee"] not in (None, "me"))
        if live and told == now["text"]:
            continue
        if live and now["push"]:
            number += 1
            previous = ref if now["invalidate"] else None
            ref, told = f"R{number}", now["text"]
            body = f"{ref} {told}"
            if previous:
                body = f"代替 {previous}。{body}"
            received.append(dict(at=at, written=at, kind="push", label="提醒",
                                 text=body, reference=ref, mail_status="current", previous=previous))
        elif ref and now["invalidate"] and (live or gone):
            body = (f"{ref} 已失效，请勿再按原提醒处理。" if gone
                    else f"请先核实 {ref} 的最新情况。")
            received.append(dict(at=at, written=at, kind="push", label="更正",
                                 text=body, reference=ref, mail_status="unavailable", previous=None))
            ref, told = None, None
        # A denied correction does not erase what already reached the owner.
        # There is no timer. Reconsider only on the next source update.
    return received


def collect(path, route):
    data = history(path)
    process = simple if route == "table" else lambda seq: through_sdk(seq, route)
    return dict(input=sha256(path.read_bytes()).hexdigest(), route=route,
                receipts={s["id"]: process(s["steps"]) for s in data}, spacing=SPACING)
