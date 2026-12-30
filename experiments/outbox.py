"""Two-store interruption experiment. One writer, ordered synthetic desk inputs, no network."""
from dataclasses import dataclass

from eventlab.attention import AttentionEngine, MarkedMail
from eventlab.desk import parse

POLICIES = ("once", "retry", "guarded", "unchecked")
CUTS = ("input_open", "input_committed", "attempted", "receipt_open", "received", "acknowledged")


def initialize(sender, recipient):
    sender.executescript("""
        CREATE TABLE inputs (stream INTEGER, step INTEGER, packet TEXT, line TEXT NOT NULL,
                             PRIMARY KEY(stream, step), UNIQUE(stream, packet));
        CREATE TABLE outgoing (stream INTEGER, packet TEXT, ref INTEGER, body TEXT, state TEXT NOT NULL,
                               PRIMARY KEY(stream, packet), UNIQUE(stream, ref));
    """)
    recipient.execute("""CREATE TABLE effects (stream INTEGER, packet TEXT, body TEXT, unique_id TEXT,
                                               UNIQUE(stream, unique_id))""")
    recipient.commit()


@dataclass
class Plan:
    ref: int
    key: str
    body: str
    eligible: bool = True


def project(sender, stream):
    """Rebuild ephemeral list state. A new grant cannot revive an earlier interruption."""
    engine = AttentionEngine()
    notices = {}
    for step, packet, line in sender.execute(
            "SELECT step,packet,line FROM inputs WHERE stream=? ORDER BY step", (stream,)):
        event = parse(line, step)
        if event.source not in ("control", "inbox"):
            raise ValueError("only mail and desk controls in this experiment")
        before = len(engine.out["notifications"])
        engine.arrive(event)
        engine.flush(step)
        for n in engine.out["notifications"][before:]:
            if n["route"] != "explicit_mark":
                raise ValueError("unexpected delivery contract")
            notices[packet] = Plan(n["ref"], n["key"], n["text"])
        for plan in notices.values():
            rev = engine.by_ref[plan.ref]
            current = engine.active.get(plan.key)
            if not (current and current[0] == plan.ref and rev.read_at is None and
                    engine.allow_marked and isinstance(engine.state.latest["inbox", plan.key], MarkedMail)):
                plan.eligible = False
    return engine, notices


def restore(sender, stream):
    engine, plans = project(sender, stream)
    recorded = {p: (ref, body) for p, ref, body in sender.execute(
        "SELECT packet,ref,body FROM outgoing WHERE stream=?", (stream,))}
    if recorded != {p: (notice.ref, notice.body) for p, notice in plans.items()}:
        raise ValueError("projection changed, stop before dispatch")
    return engine, plans


def uninterrupted(_):
    pass


def accept(sender, stream, packet, line, stop=uninterrupted):
    """Save the input and any intent atomically. An upstream retry must keep its packet id."""
    with sender:
        sender.execute("BEGIN IMMEDIATE")
        previous = sender.execute("SELECT line FROM inputs WHERE stream=? AND packet=?", (stream, packet)).fetchone()
        if previous is not None:
            if previous != (line,):
                raise ValueError("input identity reused with different content")
            return False
        step, = sender.execute("SELECT COUNT(*)+1 FROM inputs WHERE stream=?", (stream,)).fetchone()
        sender.execute("INSERT INTO inputs VALUES(?,?,?,?)", (stream, step, packet, line))
        _, plans = project(sender, stream)
        if packet in plans:
            item = plans[packet]
            sender.execute("INSERT INTO outgoing VALUES(?,?,?,?,'ready')", (stream, packet, item.ref, item.body))
        restore(sender, stream)
        stop("input_open")
    stop("input_committed")
    return True


def receive(recipient, stream, packet, body, *, unique, stop=uninterrupted):
    """The effect itself is a durable row. A separate, nontransactional popup is outside this contract."""
    with recipient:
        recipient.execute("BEGIN IMMEDIATE")
        identity = packet if unique else None
        prior = recipient.execute("SELECT body FROM effects WHERE stream=? AND unique_id=?",
                                  (stream, identity)).fetchone()
        if prior is None:
            recipient.execute("INSERT INTO effects VALUES(?,?,?,?)", (stream, packet, body, identity))
        elif prior != (body,):
            raise ValueError("receipt identity reused with different content")
        stop("receipt_open")
    stop("received")
    return "inserted" if prior is None else "repeated"


def deliver(sender, recipient, stream, packet, policy, stop=uninterrupted):
    if policy not in POLICIES:
        raise ValueError("unknown policy")
    _, plans = restore(sender, stream)
    item = plans[packet]
    state, = sender.execute("SELECT state FROM outgoing WHERE stream=? AND packet=?", (stream, packet)).fetchone()
    if state == "acknowledged":
        return "confirmed"
    if state not in ("ready", "attempted"):
        raise ValueError("unknown delivery state")
    if not item.eligible and policy != "unchecked":
        return "withheld"
    if state == "attempted" and policy == "once":
        return "unknown"
    with sender:
        sender.execute("UPDATE outgoing SET state='attempted' WHERE stream=? AND packet=?", (stream, packet))
    stop("attempted")
    effect = receive(recipient, stream, packet, item.body, unique=policy in ("guarded", "unchecked"), stop=stop)
    with sender:
        sender.execute("UPDATE outgoing SET state='acknowledged' WHERE stream=? AND packet=?", (stream, packet))
    stop("acknowledged")
    return effect
