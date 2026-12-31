"""虚构的冲印店。dev50、标准库、离线，无模型。"""
from concurrent.futures import ThreadPoolExecutor
from queue import Queue

from eventlab.session import Mailboxes, OwnerInput, Session


def run(can_correct):
    grants = {("roll", n, use) for n in (1, 2, 3) for use in ("read", "push")}
    if can_correct:
        grants.add(("roll", 3, "invalidate"))
    inbox, checks = Queue(), []

    def check(key, seq, purpose):
        allowed = (key, seq, purpose) in grants
        checks.append((key, seq, purpose))
        print("  宿主核对", key, seq, purpose, allowed)
        return allowed

    def receive(note):
        inbox.put_nowait(note)
        return True

    def take(kind, fragment):
        note = inbox.get(timeout=5)
        print("  本人收到", note.label, note.text)
        assert note.kind == kind and fragment in note.text
        return note

    box = Mailboxes({"shop": check}, explicit_recipients=True)
    shop, me = box.mailbox("shop"), OwnerInput(box)
    session = Session(box, receiver=receive, allow_once=True, track_mail=True)
    with ThreadPoolExecutor(1) as worker:
        running = worker.submit(session.run, max_calls=0)
        try:
            me.post(1, "/停")
            take("control", "暂停")
            shop.post("roll", 1, "底片在 A3 窗口自取。", direct=True)
            me.post(2, "只查一次来信 底片")
            take("chat", "底片")
            take("answer", "A3")
            me.post(3, "/开")
            take("control", "恢复")
            shop.post("roll", 2, "改在 B6 窗口领底片。", direct=True)
            old = take("push", "B6")
            shop.post("roll", 3, "底片改交策展人。", direct=False)
        finally:
            box.close()
        report = running.result()

    if can_correct:
        warning = take("push", "不能再作为依据")
        assert "策展人" not in warning.text
        assert warning.reference == old.reference and warning.mail_status == "unavailable"
    assert checks == [("roll", 1, "read"), ("roll", 2, "push"), ("roll", 3, "invalidate")]
    assert inbox.empty() and report["alerts"] == 1 + can_correct
    assert report["received"] == 6 and not report["calls"] and not report["conflicts"]


for grant in (False, True):
    print("允许通知旧件失效", grant)
    run(grant)
