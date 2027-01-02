"""Verified writes for the rule_first and focus sessions.

One finite session, one person, one activity. Source and console must share
the same clock and accepted input queue. None is only for simulate_engine.
A successful terminal write is not evidence that someone read it.
"""
from contextlib import contextmanager, nullcontext
import re
from dataclasses import replace

from .domain import VERIFY, location_name
from .live import Console
from .lookup import follow_up
from .recovery import (ONCE, ONCE_HELP, ONCE_RETRY, ONCE_UNAVAILABLE,
                       Invalidation, Original, RecoveryState)

CANCEL_NOTICE = "原集合安排已取消，新地点尚未确认。"
CHECK_SOURCE = "未读取正文。无法核实唯一且可读的当前来信，请到原信箱核对。"


def _refusal(intent):
    """The operation is public. Do not reveal even the number of matches."""
    if intent == ONCE:
        return CHECK_SOURCE + "可再指定正文里的两个词，输入“只查一次来信 同时包含「词一」「词二」”。"
    if intent.startswith("inbox_recover/") and intent.split("/")[-2] in ("search", "pair"):
        return CHECK_SOURCE + "可再指定正文里的两个词，输入“查来信 同时包含「词一」「词二」”。"
    return CHECK_SOURCE


NO_LIST = ("未读取正文。逐件核对时不显示列表。可用“查来信 关键词”，"
           "或输入“回查来信”加空格和完整的 R 号。")
NUMBER_HELP = ("未读取正文。提醒号与原件号可能不同。请在“回查来信”后加空格和完整的 R 号，"
               "或用“查来信 关键词”。")
_BARE = re.compile(r"(?:查看|回查)来信[ ]+([1-9][0-9]{0,8})[?？。]*")


class CheckedConsole(Console):
    """Reads retain their original permission, notifications use the last checked version."""


    def __init__(self, *args, source, check_mail=None, **kwargs):
        super().__init__(*args, **kwargs)
        if self.method != "rule_first" or self.out["method"] not in ("rule_first", "focus"):
            raise ValueError("Only rule_first and focus are supported")
        if source is not None and not callable(getattr(source, "read_boundary", None)):
            raise TypeError("Expected the session's LiveInbox or ReplayInput")
        self._input = source
        self._check_mail = check_mail
        self._mail_commit = None
        self._in_commit = False
        self._mail_checks = None  # Set only for explicit, synthetic capture.
        self.mail_denials = {"read": 0, "push": 0, "invalidate": 0}
        self._undelivered = {}  # Only refused direct pushes, never suppressed mail.
        self._disclosed = self._mail_link = None
        self.state = RecoveryState(global_revision=self.state.global_revision)
        self._answered = {}
        self._answered_probe = None
        self._questions = 0
        self.held = {}
        self._reading, self._correcting = set(), set()
        self.out["delayed"] = 0

    def _permitted(self, key, seq, purpose, *, reader=None):
        if self._check_mail is None:
            return True
        try:
            check = self._check_mail if reader is None else reader
            ok = check(key, seq, purpose) is True
        except Exception:
            ok = False  # An unavailable source is neither permission nor revocation.
        if not ok:
            self.mail_denials[purpose] += 1
        if self._mail_checks is not None:
            self._mail_checks.append([key, seq, purpose, ok])
        return ok

    def _receipt_detail(self, event, purpose):
        # The ordinary inbox and replay never import optional host-only facts.
        return nullcontext("")

    def _may_invalidate(self, key):
        event = self.state.latest.get(("inbox", key))
        return event is not None and self._permitted(key, event.seq, "invalidate")

    def _guard_answer(self, intent, answer, question):
        # Called only at the write boundary. Guesses made by flush_before_reads
        # cannot grant access, mutate host state or count as a completed lookup.
        # With source checks there is no list of alert numbers. Do not even
        # ask the wrong account when the two numbering systems disagree.
        bare = _BARE.fullmatch(question.strip())
        if (bare and self.state.changes is not None and self.state.mail_allowed
                and answer != self.interrupted):
            if not isinstance(answer, Original):
                return NUMBER_HELP
            card = self.state.cards.get(answer.identity[1])
            if not card or not (card.generation == int(bare[1]) == answer.number):
                return NUMBER_HELP
        if isinstance(answer, Original):
            source, key, seq = answer.identity
            if source == "inbox" and self._permitted(key, seq, "read"):
                return answer
            return _refusal(intent)
        if isinstance(answer, Invalidation):
            return answer if self._may_invalidate(answer.subject) else CHECK_SOURCE
        if intent == ONCE:
            return answer if answer in (ONCE_HELP, ONCE_RETRY, ONCE_UNAVAILABLE) else _refusal(intent)
        if intent != "mentions" and not intent.startswith("inbox_"):
            return answer
        # Lists, even short headlines or counts, lack a single proven origin.
        # Refuse the entire view. Never try to redact by inspecting mail text.
        if not self.state.mail_allowed or answer == self.interrupted:
            return answer
        if intent in ("mentions", "inbox_list") or "/page/" in intent:
            return NO_LIST
        return _refusal(intent)

    # The dispatcher owns read ordering. Store the epoch in the internal intent
    # so two equal questions straddling resume cannot grant access to each other.
    # The public result still carries its original intent, not this local token.
    during_pause = "当前设置不含来信提醒，未读取正文。你可以问“现在的提醒设置是什么？”"
    interrupted = "提问时或等待时暂停过来信提醒，未读取正文。请在恢复后重新提问。"

    def read_turn(self, event):
        return self.state.bind_read(event, super().read_turn(event))

    def read_kind(self, question):
        intent = super().read_kind(question)
        if not intent or not (intent == "mentions" or intent.startswith("inbox_")):
            return intent
        if intent == ONCE or intent.startswith("inbox_recover/"):
            return intent  # RecoveryState already checks the read epoch and number.
        epoch = self.state._read_epoch if self.state.mail_allowed else -1
        return f"bound/{epoch}/{intent}"

    @staticmethod
    def scope(token):
        if not token.startswith("bound/"):
            return None, token
        _, epoch, intent = token.split("/", 2)
        return int(epoch), intent

    def valid_read(self, epoch):
        return epoch is None or (self.state.mail_allowed and epoch == self.state._read_epoch)

    def affects_read(self, intent, event):
        local = self.scope(intent)[1]
        # The scheduler drains at most eight rows before preparing a read.
        # A follow-up already visible in the same queue cannot refer to an
        # as-yet unwritten selection. Bind it first, even across that batch edge.
        if (event.source == "chat" and local.startswith("inbox_")
                and not self.state._follow(local)
                and follow_up(event.value)):
            return True
        return super().affects_read(local, event)

    def _answer(self, event, token, at):
        if token == ONCE:
            return self.state.read_once(event)
        epoch, intent = self.scope(token)
        if self.valid_read(epoch):
            return self.state.read(intent, event.value, at, port=event.key)
        return self.interrupted if self.state.mail_allowed else self.during_pause

    def prepare_reads(self, at):
        return [self._answer(e, token, at) for e, token in self.reads]

    def flush_before_reads(self, at, waiting):
        """Let an imminent answer cover only the corresponding due write.

        This projection does not constitute delivery. After each reply a new
        arrival, expiry or revision can invalidate it. Recompute before use.
        """
        changes = self.state.changes
        if not (self.held or (self.probe_due is not None and self.probe_due <= at)
                or (self.flush_at is not None and self.flush_at <= at)
                or (changes and changes.pending and changes.deadline() <= at)):
            return self.flush(at)
        self.state.expire(at)
        try:
            # Limit speculative work to eight distinct mailbox questions.
            # Unrelated commands and repeated requests do not spend that budget.
            checked = set()
            for event, token in waiting:
                if token == "probe":
                    # Do not release the same alert immediately before the
                    # local answer. A prepared answer alone cannot cancel it.
                    self._reading.add("probe")
                    continue
                if not self.scope(token)[1].startswith("inbox_"):
                    continue
                key = token, event.identity if token == ONCE else event.value
                if key in checked:
                    continue
                if len(checked) >= 8:
                    break
                checked.add(key)
                answer = self._answer(event, token, at)
                if isinstance(answer, Original):
                    self._reading.add(answer.identity)
                elif isinstance(answer, Invalidation):
                    self._correcting.add(answer.subject)
            self.flush(at)
        finally:
            self._reading.clear()
            self._correcting.clear()

    def _fact(self):
        if self.state.conflict_at is not None:
            return VERIFY
        return self.state.place.value if self.state.place is not None else None

    def _retry_delivery(self, event):
        # Only explicit source redelivery can retry a refused push. Do not
        # create a new revision or reset its age. A mute, dispute, changed
        # body, or confirmed exposure invalidates the old candidate.
        if event.source != "inbox":
            return
        key = event.key
        card = self.state.cards.get(key)
        live = self.state.latest.get(("inbox", key))
        # Only the source can say that this active assignment was available
        # for lookup alone. Store the generation, not a copy of the body or
        # a grant. A fresh offer still needs live permission at the receiver.
        if (live is event and event.assigned and event.lookup_only
                and card and card.generation not in self.seen):
            self._undelivered[key] = card.generation
            return
        if key not in self._undelivered:
            return
        if (card is None or card.generation != self._undelivered[key]
                or live is None or card.text != live.value or card.generation in self.seen):
            self._undelivered.pop(key)
        elif (event.identity == live.identity and event.same_payload(live)
              and not (live.assigned and live.lookup_only)
              and self.state.delivery_allowed(key)):
            self._undelivered.pop(key)
            self.hold_rule_card(event, card)

    def arrive(self, event):
        prior, prior_fact = self.state.place, self._fact()
        previous = self.state.cards.get("gate")
        super().arrive(event)
        self._retry_delivery(event)
        if self.reads and self.reads[-1][0] is event:
            self.state.begin_read(event, self.scope(self.reads[-1][1])[1])
        if self.reads and self.reads[-1][0] is event and self.reads[-1][1] == "place":
            self._questions += 1
        # The organizer can close a direction or a previous request to verify.
        # Unknown, stale, disputed and unauthorised cancellations cannot do so.
        if (event.source != "organizer" or self.state.place is not event or event is prior
                or self._fact() != "取消" or "gate" not in self.state.allowed
                or (not location_name(self._disclosed) and self._disclosed != VERIFY)):
            return
        waiting = (previous is not None and previous.text == CANCEL_NOTICE
                   and previous.generation not in self.seen)
        if (not waiting and prior_fact == "取消" and prior.source == event.source):
            return  # e.g. a repeat of a cancellation that arrived during a pause
        card, _ = self.state._set(event, CANCEL_NOTICE, "gate")
        if card is not None:
            self.inline.append(card)

    def _previous_receipt(self, key, number):
        """Only link an already delivered action, never a predicted R number."""
        changes = self.state.changes
        if number is None or changes is None or key not in changes.pending:
            return None
        prior = changes.shown.get(key)
        if (prior is None or prior == number or self.state._by_subject.get(key) != number
                or not self.state.latest["inbox", key].assigned):
            return None
        return f"R{prior}" if self._may_invalidate(key) else None

    @contextmanager
    def _linked(self, number, status="current", *, replaces=None):
        # Only the dispatcher can supply this metadata. Never parse the body
        # or trust labels, keyboard input or provider-generated references.
        previous = self._mail_link
        self._mail_link = (f"R{number}", status, replaces) if number is not None else None
        try:
            yield
        finally:
            self._mail_link = previous

    def _link_answer(self, answers, replaces):
        changes = self.state.changes
        if changes is not None and len(answers) == 1:
            answer = answers[0]
            if isinstance(answer, Original):
                return self._linked(self.state._by_subject[answer.identity[1]], replaces=replaces)
            if isinstance(answer, Invalidation):
                status = "conflict" if answer.subject in self.state._disputed else "unavailable"
                return self._linked(changes.shown.get(answer.subject), status)
        return self._linked(None)

    def commit_reads(self, answers, started, at):
        # dispatch may park a question outside self.reads until its write.
        # Only the closed state reader can disclose an authoritative fact.
        count = sum(intent == "place" for _, intent in self.reads)
        fact = self._fact()
        self.reads[:] = [(e, self.scope(t)[1]) for e, t in self.reads]
        selected = tuple(self.reads)
        replaces = None
        if len(answers) == 1 and isinstance(answers[0], Original):
            key = answers[0].identity[1]
            replaces = self._previous_receipt(key, self.state._by_subject.get(key))
        if self._check_mail is not None:
            answers = [self._guard_answer(intent, answer, event.value)
                       for (event, intent), answer in zip(selected, answers, strict=True)]
        covered = [a for a in answers if isinstance(a, Original)]
        lines = [str(a) if isinstance(a, (Original, Invalidation)) else a for a in answers]
        with self._link_answer(answers, replaces):
            super().commit_reads(lines, started, at)
        # Only successful terminal writes reach this point.
        for (event, intent), answer in zip(selected, answers, strict=True):
            self.state.confirm_read(event, intent, answer)
            if self.attention is not None and isinstance(answer, Invalidation):
                self.attention.forget(answer.subject)
            if intent == "probe" and self.state.fresh_sample(at):
                card = self.state.cards.get("case")
                due = self.probe_due
                if (card and ("case" in self.held or due is not None and at >= due)
                        and answer == self.state.probe_alert(at)):
                    # Acknowledged at/after the alert boundary. A newer sample
                    # or a later run of the same condition must remain eligible.
                    self._answered_probe = card.generation, self.state.latest["probe", "case"].identity
        for original in covered:
            source, key, seq = original.identity
            self._undelivered.pop(key, None)
            if self.attention is not None and source == "inbox":
                # A read can succeed without a card (during a pause, after
                # a declined push, or on a quiet revision). It grants no
                # authority to deliver the next revision.
                self.attention.written(key)
            card = self.state.cards.get(key)
            queued = self.batch.get(key) if self.candidates.get(key) == card else None
            if queued is None and key in self.held and self.held[key][0] == card:
                queued = self.held[key][2]
            if source != "inbox" or card is None or card.category != "inbox" or queued is None:
                continue
            if queued.identity != original.identity:
                # Equal text can keep the first pending card. Only a visible
                # reference to its live replacement also acknowledges that version.
                receipt = self.state._by_number.get(original.number)
                if receipt != (key, seq) or not self._same_card(card, queued):
                    continue
            self._answered[key] = seq, card.generation
        self._questions -= count
        if count:
            self._disclosed = fact

    def _snapshot(self, now, *, restoring=None):
        if self._input is None:
            return now
        at, items = self._input.read_boundary()
        if next(iter(items), None) is not None:
            # Like a subject read, an in-progress body-free group may finish
            # across unrelated, nonurgent assignments. Never advance expiry
            # past the pending input or jump an edit, an alert or an update
            # to any member still being considered.
            if (restoring is not None and self.group_resume
                    and (self.state.read_deadline is None or self.state.read_deadline > at)
                    and all(e.source == "inbox" and e.assigned and not e.urgent
                            and e.key not in restoring for e in items)):
                return at
            # Do not advance expiry ahead of an earlier admitted edit.
            self.out["delayed"] += 1
            return None
        self.state.expire(at)
        return at

    def _subject_boundary(self, source, key):
        """Check one live subject without moving the clock of any other input."""
        at, pending = self._input.read_boundary()
        expiry = self.state.read_deadline
        if expiry is not None and expiry <= at:
            return None
        for event in pending:
            if (event.source not in {"group", "probe", "device", "screen", "organizer", "process", "inbox"}
                    or (event.source, event.key) == (source, key)):
                return None
        return at

    def _same_card(self, card, queued):
        if queued is None or queued.source != "inbox" or card.category != "inbox":
            return False
        live = self.state.latest.get(("inbox", card.key))
        return bool(live and queued.key == card.key and live.value == queued.value == card.text)

    @contextmanager
    def _committing(self):
        """No body, reference, grant or promise of a write goes to preparation."""
        if self._mail_commit is None or self._in_commit:
            yield
            return
        # A correction may choose a live replacement via publish(). Use one
        # section, even with a non-reentrant host. Never accept a suppressed
        # write error as acknowledgement of an old reference.
        self._in_commit = True
        completed = False
        try:
            with self._mail_commit():
                yield
                completed = True
            if not completed:
                raise OSError("接收器未完成写入")
        finally:
            self._in_commit = False

    def publish(self, card, at, route):
        if (self._mail_commit is not None and card.category == "inbox"
                and not card.key.startswith("group/")):
            with self._committing():
                return self._checked_publish(card, at, route)
        return self._checked_publish(card, at, route)

    def _checked_publish(self, card, at, route):
        prior = self.held.pop(card.key, None)
        if not self.state.current(card) or card.generation in self.seen:
            return
        queued = prior[2] if prior and prior[0] == card else None
        if queued is None and self.candidates.get(card.key) == card:
            queued = self.batch.get(card.key)
        at = self._subject_boundary("inbox", card.key) if route == "backlog" else self._snapshot(at)
        pending = queued
        if self._reading and self._same_card(card, queued):
            pending = self.state.latest["inbox", card.key]
        if (at is None or (pending is not None and pending.identity in self._reading)
                or (card.key == "case" and "probe" in self._reading)):
            # The batch is cleared after this flush. Retain its exact revision
            # so a later write can acknowledge it even across a preemption.
            self.held[card.key] = card, route, queued
            return
        if not self.state.current(card):
            return
        if card.key == "case":
            if not self.state.fresh_sample(at):
                self.log(at, "skip", "写出前读数已经过期")
                return
            if self._answered_probe == (card.generation, self.state.latest["probe", "case"].identity):
                self.log(at, "skip", "本人已收到同轮同版探头答复")
                return
        fact = self._fact()
        if card.key == "gate" and (self._questions or self._disclosed == fact):
            return  # The checked answer covers the same activity.
        if card.category == "inbox" and card.key in self._answered:
            event = self.state.latest.get(("inbox", card.key))
            if event is not None and self._answered[card.key] == (event.seq, card.generation):
                return
        changes = self.state.changes
        number = self.state._by_subject.get(card.key) if changes and card.category == "inbox" else None
        replaces = self._previous_receipt(card.key, number)
        if (self._check_mail is not None and card.category == "inbox"
                and not card.key.startswith("group/")):
            live = self.state.latest.get(("inbox", card.key))
            if not live or live.value != card.text:
                return
            if not self._permitted(card.key, live.seq, "push"):
                self._undelivered[card.key] = card.generation
                return
        original = card
        count = len(self.out["notifications"])
        if number is not None:
            bound = self.state.latest.get(("inbox", card.key))
            assigned = bound is not None and bound.assigned
            # A watched condition can merit attention without assigning a job.
            work = assigned and getattr(self, "work", None) is not None
            if work and self.work.mode == "urgent" and not bound.urgent and not replaces:
                # A previously shown normal item may interrupt again only
                # as a permitted correction, never as an ordinary new push.
                return
            prefix = "监测告警" if bound is not None and bound.alert_only else ("事项" if work else "来信")
            mark = "仍由你经办 · " if assigned and not work else ""
            if bound is not None and bound.urgent:
                mark = "紧急 · " + mark
            if replaces:
                mark = f"替代 {replaces}，请勿再按旧要求处理。{mark}"
            card = replace(card, text=f"{prefix} R{number} · {mark}{card.text}")
        with self._receipt_detail(bound if number is not None else None, "push") as detail:
            if detail is None:
                self._undelivered[card.key] = card.generation
                return
            if detail:
                card = replace(card, text=card.text + "，" + detail)
            if route == "backlog" or (card.category == "inbox" and self._check_mail is not None
                                       and self._input is not None and queued is not None
                                       and queued.recipient is True):
                # A host callback can overlap a later offer. Never hold the
                # formatted text or a successful grant across that boundary.
                at = self._subject_boundary("inbox", card.key)
                if at is None:
                    self.held[card.key] = original, route, queued
                    return
            with self._linked(number, replaces=replaces):
                super().publish(card, at, route)
        if number is not None and len(self.out["notifications"]) > count:
            changes.displayed(bound, number)
        if card.key == "gate" and len(self.out["notifications"]) > count:
            self._disclosed = fact

    def timer(self):
        due = super().timer()
        updates = self.state.changes
        extra = updates.deadline() if updates is not None else None
        return due if extra is None else extra if due is None else min(due, extra)

    def _restore_receipts(self, now, waiting, limit):
        """Retire only numbers previously written, never original bodies.

        By default the first correction is independent. A host with cheap
        group reads and expensive writes can instead check a full group
        first. Replace declined candidates once, then revalidate all members.
        No prior grant or receipt of an unseen version may be substituted.
        """
        updates = self.state.changes
        reserved = {}

        def collect(width):
            added = []
            for _ in range(width):
                item = updates.ready(now, self.state, waiting=waiting | reserved.keys())
                if item is None or item[0] not in updates.paused:
                    break
                key = item[0]
                receipt = updates.paused[key]
                event = self.state.latest.get(("inbox", key))
                if (self._check_mail is None or self.work.shown.get(key) != receipt.revision
                        or updates.shown.get(key) != receipt.number or event is None
                        or event.seq <= receipt.revision or key in self.state._disputed
                        or not (self.state.withdrawn(key) or event.copy_only)):
                    updates.forget(key)
                else:
                    reserved[key] = event.seq
                    added.append(key)
            return tuple(added)

        def passes():
            order = collect(limit)
            if self.group_resume and len(order) > 1:
                yield order
                # At most one refill. A long run of denials cannot monopolize
                # the consumer. New turns preempt, even inside a group.
                if len(order) == limit and len(reserved) < limit:
                    yield collect(limit - len(reserved))
                yield tuple(reversed(reserved))
            else:
                yield order[:-1]
                yield order[::-1]

        from .hub import EventHub
        source = getattr(self, "source", None)
        for group in passes():
            items = tuple(k for k in group if k in reserved)
            if not items:
                continue
            reader = (EventHub._retire_reader(source, items, self._check_mail)
                      if isinstance(source, EventHub) else None)
            for key in items:
                if not self._permitted(key, reserved[key], "retire", reader=reader):
                    # Keep only the old reference, never the grant. A later
                    # cancellation must be an independently accepted revision.
                    updates.paused.pop(key, None)
                    updates.defer(key)
                    del reserved[key]
                now = self._snapshot(now, restoring=reserved)
                if now is None:
                    return False
        keys = tuple(k for k in reserved if k in updates.paused and self.state.delivery_allowed(k))
        if not keys:
            return True
        refs = tuple(f"R{updates.shown[k]}" for k in keys)
        text = "事项 " + "、".join(refs) + " 已变化或不再适用。请勿继续按原提醒处理。"
        if len(keys) == 1:
            with self._linked(updates.shown[keys[0]], "unavailable"):
                self.emit(now, "push", "更正", text)
        else:
            self._write_corrections(now, refs, text)
        updates.started = True
        # Never consume even a single member if the receiver refused.
        for key in keys:
            if self.attention is not None:
                self.attention.forget(key)
            updates.forget(key)
        self.out["notifications"].append(dict(at=now, key=keys[0], text=text, display=text,
                                               route="correction", references=refs))
        return True

    def _corrections(self, at):
        updates = self.state.changes
        # A receiver can admit another revision or pause. Check before every write.
        while updates.pending and updates.deadline() <= at:
            with self._committing():
                if not self._correct_one(at, updates):
                    return

    def _correct_one(self, at, updates):
        now = self._snapshot(at)
        if now is None:
            return False
        reading = {identity[1] for identity in self._reading if isinstance(identity, tuple)}
        waiting = self._correcting | reading | self.held.keys()
        item = updates.ready(now, self.state, waiting=waiting)
        if item is None:
            return False
        key, text = item
        work = getattr(self, "work", None)
        if work and key in work.shown and work.mode == "paused":
            updates.hold(key, work.shown[key])
            return True
        # A previously lookup-only replacement may have gained a push
        # grant inside the original correction window. Let that exact
        # card cover the old number now, without moving any other timer.
        offer = self.batch.get(key)
        card = self.candidates.get(key)
        if (offer is not None and offer.assigned and not offer.lookup_only
                and card is not None and self.state.current(card)
                and key not in updates.paused):
            self.publish(card, now, "rule_window")
            del self.batch[key], self.candidates[key]
            if not self.batch:
                self.flush_at = None
            # On denial, go through the separate fresh invalidation check.
            return True
        if key in updates.paused and work:
            return self._restore_receipts(now, waiting, 8 if self.group_resume or updates.started else 1)
        latest = self.state.latest.get(("inbox", key))
        complete = getattr(latest, "obligation", None) is not None and key not in self.state._disputed
        if self._check_mail is not None and not self._may_invalidate(key):
            # Leave no armed timer and retain no grant. Reconsider a
            # complete task only on a new source snapshot. The owner can
            # still discard the open correction by muting this scope.
            if complete or (work and key in work.shown and work.mode != "paused" and self.state.withdrawn(key)):
                updates.defer(key)
            else:
                updates.forget(key)
            return True
        reason = "conflict" if key in self.state._disputed else "unavailable"
        if key in self.state.monitor_keys:
            text = f"监测告警 R{updates.shown[key]} 的原提醒已失效。请向来源核实当前状态。"
        elif reason == "unavailable" and getattr(latest, "unverified", False):
            text = f"事项 R{updates.shown[key]} 暂时无法核实。请先不要按原提醒行动，向来源确认。"
        elif complete and (self.state.withdrawn(key) or latest.copy_only):
            # Authority covers invalidating the old instruction, not
            # disclosing the new owner, content or reason for retirement.
            text = f"事项 R{updates.shown[key]} 的原提醒已失效，先前的安排不再适用于你。"
        elif work and key in work.shown and reason == "unavailable":
            text = f"事项 R{updates.shown[key]} 已变化或不再适用。请勿继续按原提醒处理。"
        inspected = (work and (key in work.alerts or key in work.shown)
                     and reason == "unavailable" and not getattr(latest, "unverified", False))
        with self._receipt_detail(latest if inspected else None, "invalidate") as detail:
            if detail is None:
                updates.forget(key)
                return True
            if detail:
                title = "监测告警" if key in self.state.monitor_keys else "事项"
                text = f"{title} R{updates.shown[key]} {detail}"
            if complete and self._input is not None:
                # Authority callbacks can admit an owner pause or a newer
                # revision. Yield before committing a stale correction.
                now = self._subject_boundary("inbox", key)
                if now is None:
                    return False
            with self._linked(updates.shown[key], reason):
                self.emit(now, "push", "更正", text)
        if self.attention is not None:
            self.attention.forget(key)
        updates.forget(key)
        self.out["notifications"].append(
            dict(at=now, key=key, text=text, display=text, route="correction"))
        return True

    def _resume_pushes(self, at):
        # Priority comes from the bound source, never the message body.
        urgent = {}
        if self.flush_at is not None and (self.held or at >= self.flush_at):
            urgent = {k: self.candidates[k] for k, e in self.batch.items() if e.urgent}
            if urgent:
                self.candidates = urgent | self.candidates
        waiting = sorted(self.held.items(), key=lambda pair: not getattr(pair[1][2], "urgent", False))
        for key, entry in waiting:
            card, route, queued = entry
            # A synchronous receiver may have crossed the next window boundary.
            # Use the normal final checks and never pump input inside a write.
            if (urgent and not getattr(queued, "urgent", False)
                    and (at >= self.flush_at or self._input is not None and self._input.clock() >= self.flush_at)):
                for k, candidate in urgent.items():
                    self.publish(candidate, at, "rule_window")
                    del self.candidates[k], self.batch[k]
                urgent.clear()
            # A newer revision of the same key may itself have been deferred.
            if self.held.get(key) is entry:
                self.publish(card, at, route)

    def flush(self, at):
        # The digest writes outside publish(). Defer it until pushes have
        # finished, and give it a new admission check at the same expiry tick.
        due, self.digest_at = self.digest_at, None
        self.state.expire(at)
        self._resume_pushes(at)
        super().flush(at)
        if self.state.changes is not None:
            self._corrections(at)
        if self.state.digest and due is not None:
            self.digest_at = due
            if at >= due and self._snapshot(at) is not None:
                super().flush(at)
