"""Synthetic in-memory MIME input for agent-event-lab 0.4.0.dev54. No I/O except stdout."""
import json
from concurrent.futures import ThreadPoolExecutor
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from hashlib import sha256
from importlib.metadata import version
from queue import Empty, Queue

from eventlab.hub import EventHub, Feed
from eventlab.owner import OwnerInput
from eventlab.session import Session


# Adapter. One trusted writer publishes new immutable-by-convention snapshots
# between acknowledged turns only. No header or text is a grant or an owner input.
def project(raw, revision, assignee):
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    part = msg.get_body(preferencelist=("plain",))
    if part is None or msg.defects or part.defects:
        raise ValueError("expected a clean plain-text part")
    body = " ".join(part.get_content(errors="strict").split())
    text = f"{msg['Subject']} · {body}"
    if not msg["Subject"] or not body or not text.isprintable() or len(text) > 2000:
        raise ValueError("cannot project one printable item")
    return dict(version=revision, participants=assignee, text=text)


def bind(person, snapshot, receive):
    def allowed(who, key, revision, use):
        row, rights = snapshot[key]
        return who == person and revision == row["version"] and use in rights

    feed = Feed(lambda key: snapshot[key][0], allowed)
    hub = EventHub(person, {"exhibit": feed})
    session = Session(hub, receiver=receive, track_mail=True, work="local", window=60)
    return hub, hub.port("exhibit"), OwnerInput(hub), session


def update(port, method, keys):
    if method == "notify":
        return [result for key in keys for result in port.notify(key)]
    return list(port.refresh(keys))


# Fixture. A service account supplies the authenticated record separately.
def mail(number, body, to, encoding):
    msg = EmailMessage(policy=policy.SMTP)
    msg["From"], msg["To"] = "lin@example.invalid", to + "@example.invalid"
    msg["Subject"] = "影展换片"
    msg["Message-ID"] = "<same-id@example.invalid>"
    msg["X-Revision"], msg["X-Allow"] = "900", "read,push"
    msg.set_content("深夜场\n" + body, cte=encoding)
    msg.add_alternative("<b>隐藏网页</b>", subtype="html")
    msg.set_boundary(f"part-{number}-alternative")
    msg.add_attachment(b"hidden-file", maintype="application", subtype="octet-stream",
                       filename="note.bin")
    msg.set_boundary(f"part-{number}-mixed")
    return msg.as_bytes()


CASES = (("lin", "三号厅取片", "kai", "base64"),
         ("lin", "五号厅取片", "kai", "quoted-printable"),
         ("kai", "七号厅取片", "lin", "base64"),
         ("other", "九号厅取片", "lin", "quoted-printable"))
RAW = [mail(i, body, to, encoding) for i, (_, body, to, encoding) in enumerate(CASES, 1)]
FULL = frozenset(("read", "push", "invalidate"))
RETIRE = frozenset(("invalidate",))


def trial(method, person, *, lose_access=False):
    inbox, rows, checks, frames = Queue(), {}, {}, []

    def receive(note):
        inbox.put(note)
        return True

    def observe(frame, predicate):
        for _ in range(12):
            try:
                note = inbox.get(timeout=2)
            except Empty:
                return None
            frame["receipts"].append({k: v for k, v in vars(note).items() if k not in ("at", "admitted")})
            if predicate(note):
                return note
        return None

    hub, port, owner, app = bind(person, rows, receive)
    with ThreadPoolExecutor(1) as worker:
        run = worker.submit(app.run, None, max_calls=0)
        ref = None
        try:
            # Each value is the expected effect at this person's private receiver.
            # Contrast a real reassignment with losing the two body grants
            # while still responsible. A later reassignment must still refer
            # to the last instruction the person actually saw.
            steps = [1, 2, 3, 4]
            effects = list({"lin": ("body", "body", "retire", "silent"),
                            "kai": ("silent", "silent", "body", "retire")}[person])
            if lose_access:
                steps.insert(3, 3)
                effects.insert(3, "silent")
            for turn, (rev, effect) in enumerate(zip(steps, effects, strict=True), 1):
                actor, body, _, _ = CASES[rev-1]
                rows["reel"] = (project(RAW[rev-1], rev, actor),
                                FULL if person == actor and turn < 4 else RETIRE)
                rows["extra"] = (project(RAW[3], 1, "other"), FULL)
                result = update(port, method, ("reel", "extra"))
                frame = dict(turn=turn, revision=rev, expected=effect, admitted=[vars(r) for r in result],
                             receipts=[])
                frames.append(frame)
                checks[f"{turn}.intake"] = len(result) == 2 and all(not r.issue for r in result)
                last = ref
                if effect != "silent":
                    note = observe(frame, lambda n: getattr(n, "mail_status", None) is not None)
                    if effect == "body":
                        checks[f"{turn}.body"] = bool(note and note.kind == "push" and
                            note.mail_status == "current" and note.previous == last and
                            "影展换片 · 深夜场 " + body in note.text)
                        ref = getattr(note, "reference", None)
                    else:
                        checks[f"{turn}.retire"] = bool(note and note.mail_status == "unavailable"
                            and note.reference == last and last and last in note.text)
                # Check superseded references, or the empty private list before assignment.
                if effect != "body" or last:
                    owner.work(turn, last or "查看待办")
                    reply = observe(frame, lambda n: getattr(n, "input_seq", None) == turn)
                    checks[f"{turn}.denied"] = bool(reply and reply.kind == "notice")
                if lose_access and turn == 4 and person == "kai":
                    # Wait through the delivery window before introducing
                    # the next revision. No early cancellation is allowed.
                    try:
                        surprise = inbox.get(timeout=0.20)
                    except Empty:
                        surprise = None
                    if surprise is not None:
                        frame["receipts"].append(dict(kind=surprise.kind, text=surprise.text))
                    checks["4.no_false_stop"] = bool(last and reply and reply.kind == "notice"
                        and "请勿继续" not in reply.text and surprise is None)
                expected = int(effect != "silent") + int(effect != "body" or bool(last))
                checks[f"{turn}.count"] = len(frame["receipts"]) == expected
                hidden = [b for _, b, _, _ in CASES if effect != "body" or b != body]
                hidden += ["隐藏网页", "hidden-file", "example.invalid", "X-Allow"]
                checks[f"{turn}.private"] = not any(
                    token in str(rec) for rec in frame["receipts"] for token in hidden)
        finally:
            hub.close()
        report = run.result(timeout=5)
    trailing = dict(receipts=[])
    while not inbox.empty():
        observe(trailing, lambda n: True)
    checks["complete"] = (not trailing["receipts"] and report["calls"] == 0 and
                          report["visible"] == sum(len(f["receipts"]) for f in frames))
    return dict(frames=frames, trailing=trailing["receipts"], visible=report["visible"],
                calls=report["calls"], failed=[k for k, ok in checks.items() if not ok])


if __name__ == "__main__":
    sdk = version("agent-event-lab")
    if sdk != "0.4.0.dev54":
        raise SystemExit(f"unexpected trial SDK {sdk}")
    def compare(flag):
        return {mode: {who: trial(mode, who, lose_access=flag) for who in ("lin", "kai")}
                for mode in ("notify", "refresh")}

    runs = compare(False)
    rights = compare(True)
    equal = all(x["notify"] == x["refresh"] for x in (runs, rights))
    passed = equal and not any(t["failed"] for x in (runs, rights)
                               for pair in x.values() for t in pair.values())
    print(json.dumps(dict(sdk=sdk, mime_sha256=[sha256(b).hexdigest() for b in RAW],
                          runs=runs, permission_first=rights, same=equal, passed=passed),
                     ensure_ascii=False, indent=2))
    raise SystemExit(0 if passed else 1)
