"""Two plain RFC messages, one watch, then a read grant is removed."""
import runpy
from pathlib import Path

from eventlab.hub import EventHub, Feed
from eventlab.topics import FocusOwner, FocusSession

from_eml = runpy.run_path(str(Path(__file__).with_name("eml_source.py")))["from_eml"]


def sample(message_id):
    wire = (f"Message-ID: <{message_id}@example.invalid>\r\n"
            "Date: Tue, 01 Dec 2026 09:00:00 +0800\r\n"
            "From: desk@example.invalid\r\nTo: mix@example.invalid\r\n"
            "Subject: Sound check\r\nMIME-Version: 1.0\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n"
            "Content-Transfer-Encoding: 8bit\r\n\r\n"
            "QX-48 请保留片头雨声。\r\n")
    return from_eml(wire.encode("utf-8"), version=1)


def main():
    rows = {"left": sample("studio-82"), "right": sample("studio-16")}
    assert rows["left"]["text"] == rows["right"]["text"]
    assert rows["left"]["message_id"] != rows["right"]["message_id"]
    rights = {k: {"read", "push", "invalidate"} for k in rows}
    received = []

    def permit(person, key, version, purpose):
        return (person == "reader" and key in rows and rows[key]["version"] == version
                and purpose in rights[key])

    def receive(note):
        received.append(note)
        return True

    feed = Feed(rows.get, permit, columns={"version": "version", "text": "text"})
    box = EventHub("reader", {"letters": feed})
    app = FocusSession(box, receiver=receive, track_mail=True, work="local")
    FocusOwner(box).follow(1, "letters", "QX-48")
    box.port("letters").refresh(["right", "left"])
    box.close()
    app.run(None, max_calls=0)

    sent = [n for n in received if n.kind == "push"]
    assert len(sent) == 2 and all(n.status == "current" for n in sent), "应收到两封当前原文"
    assert all("QX-48" in n.text and "片头雨声" in n.text for n in sent), "缺少关注原文"
    refs = [n.reference for n in sent]
    assert len(set(refs)) == 2 and all(r.startswith("F") and r[1:].isdigit() for r in refs)
    before = {ref: app.resolve_topic(ref) for ref in refs}
    assert set(before.values()) == {("letters", key, 1) for key in rows}, "原件映射错误"
    print("撤读前", before)

    # Leave the other grant intact. Never infer the item from the order of F numbers.
    rights["left"].remove("read")
    after = {ref: app.resolve_topic(ref) for ref in refs}
    for ref, item in before.items():
        assert after[ref] == (None if item[1] == "left" else item), "撤读后映射错误"
    print("撤读后", after)


if __name__ == "__main__":
    main()
