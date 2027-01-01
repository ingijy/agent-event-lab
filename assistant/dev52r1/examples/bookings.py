"""The host checks the principal and reads its own current booking record.

Run in the installed environment. Synthetic data only. Receiver and replay
use the same Session API as other applications. No server or network.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from queue import Queue

from eventlab import replay
from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.owner import OwnerInput
from eventlab.session import Session


@dataclass(frozen=True)
class Booking:
    edit: int
    attendant: str | None
    status: str
    instruction: str
    readable: bool = False
    visible: bool = False
    correction: bool = False
    until: int | None = None


def connect(person, lookup):
    """Replace this local mapping for another system. No ID is read from a chat."""
    def current(key):
        row = lookup(key)  # authenticated local view, refreshed by the host
        # Missing row, unknown status, or failed lookup must not become consent.
        state = {"reserved": "waiting", "collect": "active",
                 "returned": "done", "void": "cancelled"}[row.status]
        return Assignment(row.edit, row.attendant, state, row.instruction,
                          read=row.readable, push=row.visible,
                          invalidate=row.correction, expires=row.until)

    box = AssignmentInbox(person, {"music": current})
    return box, box.tasks("music")


def run(bulk):
    # The stable booking key survives corrections, completion and reassignment.
    original = Booking(1, "zhou", "reserved", "请把谱架交到松厅。", True, True, True)
    records = {"stands": original}
    box, port = connect("zhou", records.__getitem__)
    user = OwnerInput(box)
    channel = Queue()
    seen = []

    def accept(note):
        if note.kind != "chat":
            seen.append((note.label, note.text))
            channel.put(note)
        return True

    def sync():
        if bulk:
            return port.refresh(["stands"])[0]
        return port.notify("stands")

    def receive(kind, word):
        note = channel.get(timeout=5)
        if note.kind != kind or word not in note.text:
            raise ValueError((kind, word, note))

    # All producers are local. Host serialization precedes each new revision.
    def host():
        try:
            if sync().result != "inactive":
                raise ValueError("预约并不要求交接")
            records["stands"] = replace(original, edit=2, status="collect")
            sync()
            receive("push", "松厅")
            if sync().result != "unchanged":
                raise ValueError("重复的来源通知")
            move = replace(records["stands"], edit=3, instruction="请把谱架交到竹厅。")
            records["stands"] = move
            sync()
            receive("push", "竹厅")
            user.post(1, "查来信 谱架")
            receive("answer", "竹厅")
            records["stands"] = replace(move, edit=4, attendant="lin",
                                        instruction="新经办人到云厅领取谱架。",
                                        readable=False, visible=False)
            sync()
            receive("push", "先前")
            user.post(2, "查来信 谱架")
            receive("answer", "未读取正文")
        finally:
            box.close()

    app = Session(box, receiver=accept, method="focus", window=100,
                  track_mail=True, capture=True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        producer = pool.submit(host)
        receipt = app.run(None, max_calls=0)
        producer.result()
    snapshot = replay.snapshot(app)
    if len(seen) != 5 or "云厅" in repr(snapshot) or receipt != replay.verify(*snapshot):
        raise ValueError("检查重投、改派或实收回放")
    return seen


if __name__ == "__main__":
    live = run(False)
    if live != run(True):
        raise ValueError("通知和补读结果不一致")
    print("琴房预约转交接，地点更新，改由他人办理。")
    for n, (label, text) in enumerate(live, 1):
        print(n, label, text)
    print("按件通知与批量补读取得相同的五条实收。改派后未读新经办人的原文。")
