from eventlab.hub import EventHub, Feed
from eventlab.session import Session, OwnerInput

rows = {"a": {"rev": 1, "summary": "请核对第 3 份材料",
              "members": ["u1", "u2"], "signed": ["u2"]}}

def permit(person, key, version, purpose):
    return (person == "u1" and key == "a" and version == rows[key]["rev"]
            and purpose in {"read", "push", "invalidate"})

source = Feed(rows.get, permit, columns={
    "version": "rev", "text": "summary",
    "participants": "members", "completed_by": "signed",
})
box = EventHub("u1", {"in": source})
port = box.port("in")
print(port.notify("a"))
OwnerInput(box).work(1, "查看待办")
box.close()
Session(box, track_mail=True, work="local").run(None, max_calls=0)
