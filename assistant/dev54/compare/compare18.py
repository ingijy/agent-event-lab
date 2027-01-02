"""Six local receiver traces for one dev54 installation. Synthetic records only."""
import argparse
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import distribution
import json
from pathlib import Path
import re
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
VERSION = "0.4.0.dev54"
ROUTES = ("raw", "batch", "focus")
SOURCE = None


def cli():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", type=Path, help="仅供开发预检，显式指定 dev54 源码根目录")
    parser.add_argument("--scene", type=Path, default=HERE / "desk.json", help="仅供本地自编合成输入")
    parser.add_argument("--policy", choices=("yes", "no", "simple", "invalid"), default="yes")
    parser.add_argument("--service", type=int, default=30, help="逻辑毫秒")
    parser.add_argument("--chat-ms", type=int)
    parser.add_argument("--connections", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--test", action="store_true", help="仅运行随附固定测试")
    parsed = parser.parse_args()
    if parsed.test and (parsed.scene != HERE / "desk.json" or parsed.policy != "yes"
                        or parsed.service != 30 or parsed.chat_ms is not None or parsed.connections):
        parser.error("--test 仅核对固定场景，请单独运行自编输入和参数")
    return parsed


if __name__ == "__main__":
    args = cli()
    if args.source:
        SOURCE = args.source.resolve()
        project = (SOURCE / "pyproject.toml").read_text(encoding="utf8")
        if not re.search(r'^version = "' + re.escape(VERSION) + r'"$', project, re.M):
            raise ValueError("预检需要 dev54 源码")
        sys.path.insert(0, str(SOURCE))

if not SOURCE:
    dist = distribution("agent-event-lab")
    if dist.version != VERSION:
        raise ValueError("请用安装 dev54 的解释器")
    expected = Path(dist.locate_file("eventlab"))
else:
    expected = SOURCE / "eventlab"

import eventlab
from eventlab import runtime
from eventlab.changes import MailChanges
from eventlab.devices import MeterOwner, MeterSession, MeterSpec, _MeterQuestion
from eventlab.mailboxes import Mailboxes
from eventlab.meters import MeterReading
from eventlab.model import Reply
from eventlab.owner import _OwnerLookup, _OwnerChat
from eventlab.processes import Proofs, post_check

package = Path(eventlab.__file__).resolve().parent
if package != expected.resolve():
    raise RuntimeError("导入路径与所选 dev54 不符")
fingerprint = sha256(b"".join(p.name.encode() + p.read_bytes()
                               for p in sorted(package.glob("*.py")))).hexdigest()

sys.path.insert(0, str(HERE))
from ballot18 import Ballot, LIMIT, Observations, unique, require as check


def scene_from(path):
    check(path.is_file() and path.stat().st_size <= 100_000, "small local scenes only")
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def fixture(messages, schema, policy):
    # Deliberately no model client, scores, expected results, or engine state.
    entries = json.loads(messages[1]["content"], object_pairs_hook=unique)
    check(list(entries) == schema["required"], "missing or reordered rows")
    votes = {}
    if policy != "invalid":
        for k, row in entries.items():
            yes = simple(row) if policy == "simple" else policy == "yes"
            votes[k] = "是" if yes else "否"
    return Reply(json.dumps(votes, ensure_ascii=False, separators=(",", ":")), finish_reason="stop")


def simple(row):
    """An intentionally weak vote using only the serialized synthetic observations."""
    e = row["event"]
    if row["kind"] == "sample":
        return e["value"] <= row["spec"]["low"]
    if row["kind"] == "process":
        return e["code"] == 23
    if row["kind"] == "mail":
        return (row["direct"] and "请" in e["value"]) or (not row["direct"] and e["seq"] > 1)
    return False


class AwaitingVotes(MailChanges):
    """Keep the real shown/forget/mute state. An invalidation also needs its own vote."""
    def __init__(self, window):
        super().__init__(window)
        self.waiting = set()

    def revised(self, key, at, *, allowed, current, replace=False, withdrawn=False, reconsider=False):
        self.waiting.discard(key)
        super().revised(key, at, allowed=allowed, current=current, replace=replace, withdrawn=withdrawn, reconsider=reconsider)
        if self.pending.pop(key, None) is not None:
            self.waiting.add(key)

    def mute(self, keep=None):
        for key in tuple(self.waiting):
            if keep is None or not keep(key):
                self.forget(key)
        super().mute(keep)

    def forget(self, key):
        self.waiting.discard(key)
        super().forget(key)

    def confirmed(self, key, number):
        self.waiting.discard(key)
        super().confirmed(key, number)


class AwaitingProofs(Proofs):
    """Keep dev54's validation, revocation and receipt. Only defer the push."""
    def flush(self, app, at):
        pass

    def decide(self, app, event, end, yes):
        if self.pending is not event:
            return "not_pending"
        if yes:
            super().flush(app, end)
            check(self.pending is None, "proof did not finish")
            return "process"
        self.pending = None


class Deferred:
    def __init__(self, source, value):
        self.source, self.value = source, value
        self.until = source.requests[-1]["end"]

    def done(self):
        return self.source.now >= self.until

    def cancelled(self):
        return False

    def exception(self):
        # invoke() completes synchronously. Exceptions escape submit().
        return None

    def result(self):
        check(getattr(self, "joined", False) or self.done(), "early result")
        return self.value


class LogicalPool:
    """Fixed responses complete only after their assigned logical duration."""
    def __init__(self, source, max_workers):
        check(source.slots == max_workers, "slot mismatch")
        self.source, self.submitted = source, []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        for item in self.submitted:
            item.joined = True
        return False

    def submit(self, invoke, job):
        item = Deferred(self.source, invoke(job))
        self.submitted.append(item)
        return item


class Traced:
    def arrive(self, event):
        before = len(self.writes)
        super().arrive(event)
        self.source.link(before, self.source.row(event))

    def commit_reads(self, answers, started, at):
        check(len(self.reads) == 1, "expected one closed read")
        before, row = len(self.writes), self.source.row(self.reads[0][0])
        super().commit_reads(answers, started, at)
        self.source.link(before, row)

    def finish(self, job, start, end, reply):
        q = self.source.inflight.pop(id(job))
        check((start, end, reply.text) == (q["start"], q["end"], q["reply"]), "reply mismatch")
        before = len(self.writes)
        super().finish(job, start, end, reply)
        q.update(finish_prefix=self.admitted, receipts=list(range(before + 1, len(self.writes) + 1)))
        if job.kind == "chat":
            self.source.link(before, q["rows"][0])
        self.source.completed.append(q["id"])


class Product(Traced, MeterSession):
    def arrive(self, event):
        conflicts = self.state.conflicts
        retry = event.source == "inbox" and event.key in self._undelivered
        super().arrive(event)
        if event.source == "inbox":
            live = self.state.latest.get(("inbox", event.key))
            # On a same-revision conflict latest remains the *first* copy.
            # Record the other copy, which actually initiated the correction.
            if (live is event or self.state.conflicts > conflicts or
                    (retry and event.key not in self._undelivered and live and
                     live.identity == event.identity and live.same_payload(event))):
                self.source.causes[event.key] = self.source.row(event)


class VotedSession(MeterSession):
    """Only the foreground dispatcher writes. Bind YES to this occurrence, never to a text."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.state.changes = AwaitingVotes(self.window)
        self.state.proofs = AwaitingProofs()
        self.device_epoch = 0
        self.group = []
        self.deadline = None
        self.grants, self.verdicts, self.covered = {}, [], set()
        self.reoffers, self.disputes = set(), {}

    def route_card(self, event, card):
        check(event.source == "inbox", "unsupported automatic card")
        return True  # local lookup state remains intact, no automatic dispatch

    def hold_rule_card(self, event, card):
        # With route_card intercepted, this callback can only be reached for
        # an explicit source retry of a denied push. Require its own ballot.
        self.reoffers.add(id(event))

    def _receive(self, event):
        status = super()._receive(event)
        self._due.clear()
        self._undisclosed.clear()
        return status  # transport status only, never a low-episode recommendation

    def commit_reads(self, answers, started, at):
        intents = [token for _, token in self.reads]
        super().commit_reads(answers, started, at)
        for token in intents:
            if token.startswith("meter/") and (key := self._aliases.get(token[6:])):
                reading = self._meters.current(key, at)
                if reading is not None:
                    self.covered.add((key, reading))

    def _submit(self, at):
        jobs = tuple(self.group)
        self.queue(Ballot("event", at, tuple(self.source.raw[r["i"]-1] for r in jobs), history=jobs))
        self.group.clear()
        self.deadline = None

    def _collect(self, event, row):
        if self.deadline is not None and event.at >= self.deadline:
            self._submit(self.deadline)
        item = self.source.visible.get(row["i"])
        if item is None:
            return
        self.group.append(item)
        if self.source.method != "batch" or len(self.group) == LIMIT:
            self._submit(event.at)
        elif self.deadline is None:
            self.deadline = event.at + self.window

    def arrive(self, event):
        row = self.source.ledger[-1]
        check(self.source.raw[-1] is event and row["i"] == self.admitted + 1, "row binding")
        self._collect(event, row)  # send every raw observation before applying product policy
        conflicts = self.state.conflicts
        super().arrive(event)
        if event.source == "inbox" and self.state.conflicts > conflicts:
            self.disputes[event.key] = event
        # Mail-only changes must not revoke unrelated pending sensor alerts.
        if event.source == "control" and not self._allowed("glue"):
            self.device_epoch += 1
        if event.source == "device":
            self.grants[row["i"]] = self.device_epoch if self._allowed(event.key) else None
        if event.source == "inbox":
            self.grants[row["i"]] = self.state._read_epoch if self.state.mail_allowed else None

    def timer(self):
        return min((x for x in (self.deadline, super().timer()) if x is not None), default=None)

    def flush(self, at):
        if self.deadline is not None and at >= self.deadline:
            self._submit(self.deadline)
        super().flush(at)

    def _device(self, event, i, now):
        if not self._allowed(event.key):
            return "muted"
        if event.operation != "sample":
            return "connection"
        status = dict(self._device_status)[i]
        if status != "accepted":
            return status
        reading = MeterReading(event.generation, event.seq, event.sample_ms, event.value)
        current = self._meters.current(event.key, now)
        if current != reading:
            return ("expired_at_write" if now - event.sample_ms >= self._specs[event.key].ttl_ms
                    else "different_reading_or_connection")
        if (event.key, reading) in self.covered:
            return "already_read"
        # A positive vote for a fresh high reading really can interrupt. Do not
        # import the product alarm threshold, episode latch, or pending card.
        text = self._visible(event.key, reading)
        self.log(now, "push", text)
        self.out["notifications"].append(dict(at=now, key="device/"+event.key, text=text,
                                               display=text, route="vote"))
        self.covered.add((event.key, reading))
        return "device"

    def _mail(self, event, now):
        key, changes = event.key, self.state.changes
        if not self.state.mail_allowed:
            return "muted"
        live = self.state.latest.get(("inbox", key))
        disputed = key in self.state._disputed
        if disputed and self.disputes.get(key) is not event:
            return "disputed"
        if not disputed and live is not event and not (
                id(event) in self.reoffers and live and live.identity == event.identity and live.same_payload(event)):
            return "different_revision_or_retry"
        prior = len(self.writes)
        if disputed or not event.addressed:
            if key not in changes.waiting or key not in changes.shown:
                return "no_visible_original"
            changes.waiting.remove(key)
            changes.pending[key] = now
            super()._corrections(now)  # real per-purpose check, body-free reference, acknowledgement
            return "correction" if len(self.writes) > prior else "invalidate_denied"
        if changes.shown.get(key) == self.state._by_subject.get(key):
            return "already_read"
        card = self.state.cards.get(key)
        if card is None or card.text != event.value:
            return "no_live_original"
        if card.generation in self.seen:
            return "already_sent"
        self.publish(card, now, "vote")  # dev54 rechecks account, revision, purpose and receipt
        return "mail" if len(self.writes) > prior else "push_denied"

    def _release(self, event, i, end):
        now = self._snapshot(end)
        check(now == end, "dispatcher must admit pending arrivals before writing")
        if self.grants[i] is None:
            return "muted_at_arrival"
        epoch = self.device_epoch if event.source == "device" else self.state._read_epoch
        if self.grants[i] != epoch:
            return "permission_epoch_changed"
        if event.source == "device":
            return self._device(event, i, now)
        return self._mail(event, now)

    def finish(self, job, start, end, reply):
        if job.kind != "event":
            return super().finish(job, start, end, reply)
        self.record_call(job, start, end, reply.usage, reply.finish_reason)
        try:
            selected = {id(e) for e in job.votes(reply)}
        except (ValueError, TypeError, RecursionError):
            selected = None  # invalid whole response. Never send a valid-looking prefix.
        for event, row in zip(job.events, job.history, strict=True):
            i = row["i"]
            before = len(self.writes)
            yes = None if selected is None else id(event) in selected
            if event.source == "process":
                status = self.state.proofs.decide(self, event, end, yes)
            elif yes:
                status = self._release(event, i, end)
            if not yes:
                status = "no" if yes is False else "invalid_batch"
            link = before+1 if len(self.writes) > before else None
            check(len(self.writes) <= before+1 and (link is None or yes), "unvoted write")
            self.verdicts.append(dict(i=i, at=end, yes=yes, result=status, receipt=link))


class Votes(Traced, VotedSession):
    pass


class Trial(Mailboxes):
    """Admit one logical timestamp at a time to the installed foreground dispatcher."""
    def __init__(self, scene, method, slots, *, service, chat_ms, policy, connections, access, ordinary):
        check(method in ROUTES and policy in ("yes", "no", "simple", "invalid"), "bad route")
        check(type(slots) is int and slots in (1, 2), "capacity")
        check(type(connections) is bool and type(ordinary) is bool, "bad switch")
        self.chat_ms = service if chat_ms is None else chat_ms
        check(all(type(n) is int and 1 <= n <= 60_000 for n in (service, self.chat_ms)), "duration")
        self.method, self.slots, self.policy, self.service = method, slots, policy, service
        self.connections, self.ordinary = connections, ordinary
        self.observer = Observations(connections=connections)
        self.visible, self.positions, self.causes, self.write_rows = {}, {}, {}, []
        self.free, self.inflight, self.completed = [0] * slots, {}, []
        self.steps, self.spec = scene["steps"], MeterSpec(**scene["meter"])
        check(0 < len(self.steps) <= 100 and sum(s[1] == "process" for s in self.steps) <= 4,
              "at most 100 rows, 4 fixed process checks")
        self.now = self.turn = self.cursor = 0
        self.ports, self.raw, self.ledger, self.checks = [], [], [], []
        self.revisions, self.acks, self.requests = {}, [], []
        check(all(type(t) is int and t >= 0 and type(k) is str
                  and p in ("read", "push", "invalidate") and type(b) is bool
                  for t, k, p, b in access), "bad access rule")

        def permit(key, seq, purpose):
            allowed = True
            for t, k, p, b in access:
                if t <= self.now and (k, p) == (key, purpose):
                    allowed = b
            ok = allowed and self.revisions.get(key) == seq
            self.checks.append([self.now, "desk", key, seq, purpose, ok])
            return ok

        super().__init__({"desk": permit}, explicit_recipients=True)
        self.owner = MeterOwner(self)
        cls = Product if method == "focus" else Votes
        self.engine = cls(self, {"glue": self.spec}, slots=slots, allow_once=True,
                          method="focus" if method == "focus" else "rule_first",
                          capture=True, track_mail=True, receiver=self.ack)

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        check(len(active) <= self.slots, "slot overflow")
        due = [f.until for f in active]
        if deadline is not None:
            due.append(deadline)
        if self.cursor < len(self.steps):
            due.append(self.steps[self.cursor][0])
        if due:
            tick = min(due)
            check(type(tick) is int and tick >= self.now, "arrival order")
            self.now = tick
        while self.cursor < len(self.steps) and self.steps[self.cursor][0] == self.now:
            self.post_step(*self.steps[self.cursor][1:])
            self.cursor += 1
        if self.cursor == len(self.steps):
            self.close()

    def post_step(self, kind, *args):
        if kind == "open":
            check(not args, "open takes no arguments")
            self.ports.append(self.engine.open("glue", timeout=0))
        elif kind in {"sample", "close"}:
            gen, *data = args
            check(type(gen) is int and 1 <= gen <= len(self.ports), "unknown generation")
            port = self.ports[gen - 1]
            (port.post if kind == "sample" else port.close)(*data, timeout=0)
        elif kind in {"owner", "once"}:
            self.turn += 1
            if kind == "once" and self.ordinary:
                self.post("chat", self.owner.key, self.turn, *args, ordered=True, timeout=0)
            else:
                (self.owner.post_once if kind == "once" else self.owner.post)(self.turn, *args, timeout=0)
        elif kind == "mail":
            key, seq, direct, body = args
            self.mailbox("desk").post(key, seq, body, direct=direct, timeout=0)
            self.revisions[key] = max(seq, self.revisions.get(key, 0))
        elif kind == "process":
            # Select a bundled sample, never synthesize a return code or live tag.
            valid, = args
            check(type(valid) is bool, "choose the complete (true) or missing-page (false) proof")
            post_check(self, valid, timeout=0)
        else:
            raise ValueError("unsupported source " + repr(kind))

    def pop_due(self, at):
        event = super().pop_due(at)
        if event is not None:
            i = len(self.raw) + 1
            tick, kind, *_ = self.steps[i-1]
            check(tick == event.at, "admission clock")
            row = dict(i=i, kind=kind, event=asdict(event))
            if kind == "mail":
                row.update(direct=event.recipient)
            if kind in ("sample", "close", "open"):
                row.update(spec=asdict(self.spec))
            if kind in ("owner", "once"):
                row.update(owner_port=type(event) is _OwnerLookup)
            self.raw.append(event)
            self.ledger.append(row)
            self.positions[id(event)] = i
            item = self.observer.observe(row)
            if item is not None:
                self.visible[i] = item
        return event

    def row(self, event):
        if id(event) in self.positions:
            return self.positions[id(event)]
        # MeterSession may bind an authenticated deferred owner question to an
        # ordinary chat at admission. It must retain every wire field, including
        # the owner's key and sequence. Never join different questions by text.
        check(type(event) is _OwnerChat, "unexpected replacement")
        matches = [i for i, original in enumerate(self.raw, 1)
                   if type(original) is _MeterQuestion and asdict(original) == asdict(event)]
        check(len(matches) == 1, "cannot trace deferred question")
        return matches[0]

    def ack(self, note):
        check(note.at == self.now, "write clock")
        self.write_rows.append(None)
        if self.method == "focus" and note.kind == "push":
            if getattr(note, "reference", None):
                tick, account, key, seq, purpose, ok = self.checks[-1]
                check(ok and tick == note.at and purpose in ("push", "invalidate"), "no write check")
                live = self.engine.state.latest["inbox", self._handles[account, key]]
                check(live.seq == seq, "version changed")
                self.write_rows[-1] = self.causes[live.key]
            elif note.label == "本机校验":
                self.write_rows[-1] = next(i for i, status in reversed(self.engine.state.proofs.status)
                                           if status == "queued")
            else:  # This adapter supports exactly one device.
                self.write_rows[-1] = next(i for i, status in reversed(self.engine._device_status)
                                           if status == "accepted")
        self.acks.append(asdict(note))
        return True

    def link(self, before, i):
        for index in range(before, len(self.acks)):
            check(self.write_rows[index] is None, "ambiguous output")
            self.write_rows[index] = i

    def respond(self, job):
        messages = job.messages()
        q = dict(kind=job.kind, messages=messages, ready=job.ready, start=self.now)
        if job.kind == "chat":
            reply = Reply("离线占位", finish_reason="stop")
        else:
            check(job.kind == "event" and isinstance(job, Ballot), "unexpected route")
            q["schema"] = job.response_schema()
            reply = fixture(messages, q["schema"], self.policy)
        q.update(reply=reply.text, finish_reason=reply.finish_reason)
        self.requests.append(q)
        rows = [self.row(e) for e in job.events]
        occupied = self.chat_ms if job.kind == "chat" else self.service
        lane = next(i for i, free in enumerate(self.free) if free <= self.now)
        self.free[lane] = self.now + occupied
        q.update(id=len(self.requests), slot=lane + 1, start_prefix=self.engine.admitted,
                 rows=rows, end=self.free[lane], content_bytes=job.content_bytes())
        self.inflight[id(job)] = q
        check(job.ready <= self.now and max(rows) <= self.engine.admitted, "future membership")
        if job.kind == "event":
            q["history"] = job.history_counts()
            body = json.loads(q["messages"][1]["content"], object_pairs_hook=unique)
            check(list(body) == q["schema"]["required"] and
                  list(body.values()) == [self.visible[i] for i in rows], "payload changed")
        return reply

    def execute(self):
        engine = self.engine
        with patch.object(runtime, "ThreadPoolExecutor", lambda max_workers: LogicalPool(self, max_workers)):
            summary = engine.run(self.respond, max_calls=len(self.steps))
        check(engine.events == [r["event"] for r in self.ledger] and
              len(self.ledger) == len(self.steps) == summary["received"], "input loss")
        check(engine._recipient_rows == [[r["i"], r["direct"]] for r in self.ledger if "direct" in r] and
              engine._once_rows == [r["i"] for r in self.ledger if r.get("owner_port")], "port loss")
        # Only the live owner port receives a return address. On portable
        # replay the same visible text must match without authenticating it.
        for receipt, wire, i in zip(self.acks, engine.writes, self.write_rows, strict=True):
            visible = {k: v for k, v in wire.items() if k != "printed_ns"}
            if i and type(self.raw[i-1]) in (*engine._local_turns, _MeterQuestion) and wire["kind"] in ("chat","control","answer","notice"):
                origin = self.raw[i-1]
                if "answer_to" in wire:
                    check((wire["owner_key"], wire["answer_to"]) == (origin.key, origin.seq), "wrong reply owner")
                else:
                    visible.update(owner_key=origin.key, input_seq=origin.seq)
            check(receipt == visible and wire["printed_ns"] == wire["at"] * 1_000_000,
                  ("receiver mismatch", receipt, visible))
        check(not self.inflight and len(self.completed) == len(self.requests), "missing completion")
        for no, call in zip(self.completed, engine.out["calls"], strict=True):
            q = self.requests[no - 1]
            check(all(call[k] == q[k] for k in ("kind", "ready", "start", "end")), "clock loss")
        verdicts = getattr(engine, "verdicts", [])
        if self.method != "focus":
            check([v["i"] for v in verdicts] == list(self.visible) and not engine.group, "missing vote")
            for v in verdicts:
                if v["receipt"]:
                    index = v["receipt"] - 1
                    check(self.write_rows[index] is None and self.acks[index]["kind"] == "push", "wrong vote")
                    self.write_rows[index] = v["i"]
            check([v["receipt"] for v in verdicts if v["receipt"]] ==
                  [n for n, w in enumerate(self.acks, 1) if w["kind"] == "push"], "push bypassed ballot")
        signals = [dict(i=r["i"], request=None, receipts=[]) for r in self.ledger]
        for q in self.requests:
            for i in q["rows"]:
                check(signals[i-1]["request"] is None, "duplicate request member")
                signals[i-1]["request"] = q["id"]
        for n, (i, w) in enumerate(zip(self.write_rows, self.acks, strict=True), 1):
            check(i and i <= w["admitted"], "output without origin")
            signals[i-1]["receipts"].append(n)
        return dict(method=self.method, slots=self.slots, policy=self.policy, service_ms=self.service,
                    chat_ms=self.chat_ms, connections=self.connections, inputs=self.ledger, checks=self.checks,
                    process_status=engine.state.proofs.status,
                    device_status=engine._device_status, requests=self.requests, completion_order=self.completed,
                    content_bytes=sum(q["content_bytes"] for q in self.requests), verdicts=verdicts,
                    signals=signals, write_rows=self.write_rows, writes=self.acks, summary=summary,
                    version=VERSION, loaded="source" if SOURCE else "installed",
                    source_sha256=fingerprint, slot_ms=sum(q["end"] - q["start"] for q in self.requests),
                    invalid_votes=sum(v["yes"] is None for v in verdicts), real_model_calls=0, tokens=None)


def compare(scene=None, *, service=30, chat_ms=None, policy="yes", connections=False,
            access=(), ordinary=False):
    scene = scene_from(HERE / "desk.json") if scene is None else scene
    runs = [Trial(scene, m, s, service=service, chat_ms=chat_ms, policy=policy, connections=connections,
                  access=access, ordinary=ordinary).execute() for s in (1, 2) for m in ROUTES]

    def chats(r):
        return [(q["rows"], q["messages"]) for q in r["requests"] if q["kind"] == "chat"]

    def payload(r):
        return [(q["messages"][0], item) for q in r["requests"] if q["kind"] == "event"
                for item in json.loads(q["messages"][1]["content"]).values()]

    for r in runs:
        check(all(r[k] == runs[0][k] for k in ("inputs", "device_status", "process_status")),
              "different input or transport")
        check(chats(r) == chats(runs[0]), "different free question")
        if r["method"] != "focus":
            check(payload(r) == payload(runs[0]), "different observations")
    return runs


if __name__ == "__main__":
    if args.test:
        from test_compare18 import verify
        results = verify(sys.modules[__name__])
        if args.json:
            print(json.dumps(results, ensure_ascii=False, indent=2))
        else:
            print(VERSION, results["loaded"], results["comparisons"], "组通过，共", results["traces"],
                  "路。本机固定验页", results["process_calls"], "次，真实模型调用 0。")
    else:
        traces = compare(scene_from(args.scene), service=args.service, chat_ms=args.chat_ms,
                         policy=args.policy, connections=args.connections)
        if args.json:
            print(json.dumps(traces, ensure_ascii=False, indent=2))
        else:
            print(VERSION, traces[0]["loaded"], "固定投票", args.policy, "逻辑毫秒，模型调用 0，Token 未知。")
            print("槽 路径    请求数 正文字节 普通问答[行,开始,写出] 主动写出[行,时刻]")
            for t in traces:
                chat = [[q["rows"][0], q["start"], q["end"]] for q in t["requests"] if q["kind"] == "chat"]
                push = [[i, w["at"]] for i, w in zip(t["write_rows"], t["writes"]) if w["kind"] == "push"]
                print(t["slots"], t["method"].ljust(6), len(t["requests"]), t["content_bytes"], chat, push)
