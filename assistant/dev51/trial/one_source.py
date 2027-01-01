from eventlab.facts import Feed
from eventlab.hub import EventHub
from eventlab.integrated import IntegratedSession

rows = {"item": {"rev": 1, "body": "备件到站，请查看东侧卸货口。"}}

def permit(who, key, version, use):
    return (who == "me" and key in rows and rows[key]["rev"] == version
            and use in {"read", "push"})

def receive(note):
    print(note.line(), end="", flush=True)
    return True

feed = Feed(rows.get, permit, columns={"version": "rev", "text": "body"})
hub = EventHub("me", {"parcel": feed})
app = IntegratedSession(hub, receiver=receive, source_labels={"parcel": "站点"},
                        instant_topics=("parcel",))
app.owner.submit(1, "站点一提到「备件」就提醒我。")
hub.port("parcel").notify("item")
hub.close()
app.run(None, max_calls=0)
