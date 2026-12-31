"""Frozen engineering transfer. Single-clock playback against the installed public SDK.
The confirmation driver is outside the product. Its role is a user,
not an oracle granting the engine an extra word or a new permission.
"""
from dataclasses import asdict
import json
from hashlib import sha256
from importlib.metadata import version
from eventlab.facts import Feed
from eventlab.hub import EventHub
from eventlab.integrated import IntegratedSession
from eventlab.meters import MeterSpec

# User actions fixed before running either product. "+" and "-" allow
# selecting a unique *correct* proposal explicitly displayed to the user.
ACTIONS = ("+?-?",)*6 + ("!+?-", "+!-?")


class ClockHub(EventHub):
    def __init__(self, *args, **opts):
        self.t = 0
        self.timeline = []
        self.ticks = 0
        super().__init__(*args, **opts)

    def clock(self):
        return self.t

    def pause(self, active, deadline):
        self.ticks += 1
        if self.ticks > 256 or active:
            raise RuntimeError("unexpected clock or provider")
        if self.due(self.t):
            return
        if self.timeline and (deadline is None or self.timeline[0][0] <= deadline):
            self.t, change = self.timeline.pop(0)
            change()
        elif deadline is not None:
            self.t = max(self.t, deadline)
        else:
            self.close()


def accept_only(option, label, word, operation, text):
    # Never give a hint, rephrase a sentence or infer intent from a missing offer.
    action = {"+": "follow", "-": "unfollow"}.get(operation)
    return bool(action and option.source == "feed" and option.action == action
                and option.term == word and not option.old and label in option.description
                and word in option.description and option.command in text
                and option.description in text)


def interaction(label, lines, confirm, route, immediate):
    docs, checks, notes = {}, [], []
    def permit(person, key, rev, purpose):
        allowed = (person == "me" and docs.get(key, {}).get("rev") == rev
                   and purpose in ("read", "push"))
        checks.append([hub.t, key, rev, purpose, allowed])
        return allowed

    def receive(note):
        notes.append(note)
        return True

    hub = ClockHub("me", {"feed": Feed(docs.get, permit, columns={"version":"rev","text":"line"})})
    options = {"instant_topics": ("feed",)} if immediate else {}
    # The old integrated keyboard required a local point. Use the same
    # unrelated inert point on both versions. No read or event on this port.
    app = IntegratedSession(hub, {"spare": MeterSpec("备用表", "频度", "次", 120, 1, 5000)},
                            receiver=receive, source_labels={"feed": label}, window=10,
                            on_chat_limit="report", **options)
    port = hub.port("feed")
    rows, seq = [], 0
    def say(line):
        nonlocal seq
        seq += 1
        try:
            app.owner.submit(seq, line)
        except ValueError as error:
            rows[-1]["errors"].append(str(error))
        return seq

    def ask(text):
        rows.append(dict(say=text, before=app.topics, revision=app.topic_revision,
                         mark=len(notes), errors=[], extra=None))
        rows[-1]["seq"] = say(text)

    def decide(index):
        row = rows[-1]
        row["without_confirmation"] = app.topics
        offered = [n for n in notes[row["mark"]:] if n.origin == ("manual", row["seq"])
                   and len(getattr(n, "options", ())) == 1]
        if len(offered) == 1 and confirm(index, offered[0].options[0], offered[0].text):
            command = offered[0].options[0].command
            row["extra"] = [say(command), command]

    def post(index, body):
        key = "item" + str(index + 1)
        docs[key] = dict(rev=1, line=body)
        rows[-1].update(after=app.topics, current_revision=app.topic_revision,
                        emitted=hub.clock(), body=body)
        decision, = port.notify(key) if route == "notify" else port.refresh([key])
        rows[-1]["admission"] = decision.issue or decision.status

    def end():
        row = rows[-1]
        row["received"] = [dict(data=asdict(n), origin=n.origin) for n in notes[row["mark"]:]]
        row["at_end"] = app.topics
        row["end"] = hub.clock()

    for i, (line,body) in enumerate(lines):
        at = 1000 * i + 10
        hub.timeline.extend([(at, lambda t=line: ask(t)), (at+100, lambda j=i: decide(j)),
                             (at+200, lambda j=i,b=body: post(j,b)), (at+800, end)])
    result = app.run(None, max_calls=0)
    if len(rows) != len(lines) or sum(len(r["received"]) for r in rows) != len(notes) or result["calls"]:
        raise ValueError("incomplete interaction")
    return dict(summary=result, grants=checks, rows=rows)


def run(path, immediate):
    raw = path.read_bytes()
    scripts=json.loads(raw)
    assert len(scripts)==len(ACTIONS)
    results = []
    for route in ("notify", "refresh"):
        for script, actions in zip(scripts, ACTIONS):
            def accept(i, option, text):
                return accept_only(option, script["name"], script["term"], actions[i], text)
            lines = [(r["say"], r["body"]) for r in script["turns"]]
            assert len(lines)==len(actions)
            trace = interaction(script["name"], lines, accept, route, immediate)
            trace.update(id=script["id"], path=route)
            results.append(trace)
    return dict(version=version("agent-event-lab"), input=sha256(raw).hexdigest(),
                opt_in=immediate, traces=results)
