"""Integration glue. All subscribers see the same raw facts. No application action labels."""
from eventlab.hub import EventHub, Feed, Watch
from eventlab.session import OwnerInput, Session


def connect(person, tables, config, grants, receiver, slots):
    feeds = {}
    for name, schema in config["feeds"].items():
        def permit(user, key, version, purpose, origin=name):
            return purpose in grants[origin].get(user, ())
        feeds[name] = Feed(tables[name].get, permit, **schema)
    watches = {name: Watch(**fields) for name, fields in config["watches"].items()}
    hub = EventHub(person, feeds, watches=watches, lead_ms=config["lead_ms"])
    app = Session(hub, receiver=receiver, slots=slots, track_mail=True, work="local",
                  capture=True, window=40, on_chat_limit="report")
    return hub, OwnerInput(hub), app
