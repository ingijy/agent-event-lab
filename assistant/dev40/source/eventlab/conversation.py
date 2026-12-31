"""Optional bounded context for one authenticated owner port at a time.

Only ordinary user questions can contribute text. Model output may label a
draft as an update. It cannot grant access, cancel a job or run a command.
"""
from dataclasses import dataclass, replace
import json
import re
import unicodedata

from .model import _unique_fields
from .owner import _AnswerEdit
from .questions import QuestionJob


HISTORY = 4
MAX_BYTES = 1700
_NUMBER = r"([1-9][0-9]{0,15})"
_PICK = re.compile(rf"接着改 +{_NUMBER} +{_NUMBER}")
_NEW = re.compile(rf"单独答 +{_NUMBER}")
_RESTORE = re.compile(rf"另取提问 +{_NUMBER}")
_CHOICE = re.compile(r"(?:接着改|单独答|另取提问) +[0-9]")


def conversation_control(text):
    """Conversation controls must never become model prompts on a disabled desk."""
    return text == "清空对话" or bool(_CHOICE.match(text))


def _words(text):
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold())


def candidate(prior, text):
    """Choose context, not authority. Evidence shared across tasks cannot distinguish them."""
    if len(prior) == 1:
        return next(iter(prior))
    if not prior:
        return None
    previous = {n: _words(question) for n, question in prior.items()}
    scores = dict.fromkeys(prior, 0)
    for index, word in enumerate(_words(text)):
        for start in range(len(word) - 1):
            leading = int(index == 0 and start == 0)
            # A longer exact match always dominates a shorter match at the same position.
            for stop in range(min(len(word), start+9), start+1, -1):
                part = word[start:stop]
                matches = [n for n, words in previous.items() if any(part in w for w in words)]
                if len(matches) == 1:
                    n = matches[0]
                    scores[n] = max(scores[n], stop-start+leading)
                if matches:
                    break
    best = max(scores.values())
    hits = [n for n, score in scores.items() if score == best]
    return hits[0] if best >= 3 and len(hits) == 1 else None


@dataclass(frozen=True)
class ContextQuestion(QuestionJob):
    """The whole model input is available from messages() and response_schema()."""
    reference: int | None = None
    question: str = ""
    received: str = ""
    intent_only = True

    def messages(self):
        system = ("你是只写文字的助手，没有执行工具。只完成最后一条用户请求，按用户要求输出中文成品，不猜、不加解释。"
                  "如果另做一件，action 为 NEW，即使格式相同，也只写新增的内容，不要重复前一件。")
        if self.reference is not None:
            system += ("如果用户纠正刚才那件内容，action 为 EDIT，根据原要求只改指定处，完整保留其他未改细节。"
                       "不能确定要修改的对象时，action 为 ASK，只问一个能区分对象的问题。")
        else:
            system += "修改之前某项内容时，action 为 EDIT。由于修改的目标未确定，必须先问清是哪件。没说清的地方只问一个能区分对象的问题。"
        if type(self.events[0]) is _AnswerEdit:
            system = ("用户已选中下面这一份草稿。你只有改写文字的权限，不能改设置、查资料或执行操作。"
                      "只按最后的要求改这份稿，保留其余事实、数字和版式。给出完整改稿时选 EDIT。"
                      "无法确定改法时选 ASK。不要加解释。")
        messages = [dict(role="system", content=system)]
        if self.reference is not None:
            messages.append(dict(role="user", content=self.question))
            messages.append(dict(role="assistant", content=self.received or "这份请求已收到，暂未交付。"))
        messages.append(dict(role="user", content=self.events[0].value))
        return messages

    def response_schema(self):
        actions = ["EDIT", "ASK"] if type(self.events[0]) is _AnswerEdit else ["NEW", "EDIT", "ASK"]
        fields = dict(action=dict(type="string", enum=actions), text=dict(type="string"))
        return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)

    def decode(self, reply):
        if reply.finish_reason not in (None, "stop") or not isinstance(reply.text, str):
            return "ASK", None
        try:
            result = json.loads(reply.text, object_pairs_hook=_unique_fields)
        except (ValueError, RecursionError):
            return "ASK", None
        if not isinstance(result, dict) or set(result) != {"text", "action"}:
            return "ASK", None
        action, text = result["action"], result["text"]
        if (action not in ("NEW", "EDIT") or type(text) is not str or re.search(r"[\ud800-\udfff]", text)
                or not any(c.isprintable() and not c.isspace() for c in text)):
            return "ASK", None
        return action, replace(reply, text=text)


@dataclass
class _Turn:
    key: str
    number: int
    question: str
    candidates: tuple[int, ...] = ()
    reference: int | None = None
    borrowed: int | None = None
    state: str = "running"
    hidden: bool = False
    explicit: bool = False
    bound: bool = False
    truncated: bool = False
    correction: bool = False
    until: int | None = None
    waiting_notice: bool = False
    offered: tuple[int, ...] = ()
    pending: tuple | None = None
    delivered: str = ""


class Conversation:
    """Single writer, driven by the session's existing arrival and timer loop."""
    def __init__(self, clock, wait_ms):
        self.clock = clock
        self.wait_ms = wait_ms
        self.streams = {}
        self.paused = lambda key, seq: False

    def _remove(self, app, key, number):
        stream = self.streams[key]
        stream.pop(number, None)
        # A confirmation may remove a prompt while other requests use it.
        # Invalidate only the proposed link; do not discard another request.
        for child in stream.values():
            if child.reference == number and child.state != "sent":
                child.reference = None
                if child.correction:
                    self._ask(child)
        if number in app._ordinary.current.get(key, {}):
            app._ordinary.retire(key, number)

    @staticmethod
    def _ask(turn):
        turn.state = "asking"
        turn.pending = None
        turn.correction = False

    @staticmethod
    def _eligible(turn):
        return bool(turn and not turn.hidden and not turn.correction
                    and (turn.state in ("ready", "sent")
                         or (turn.state == "running" and not turn.candidates))
                    and len(turn.question.encode()) <= MAX_BYTES)

    def withdraw(self, app, key, number, at):
        """An explicit withdrawal also invalidates drafts that used that context."""
        stream = self.streams.get(key)
        if not stream:
            return
        gone = {number}
        affected = []
        # Positive proof of non-dispatch. A reply may already be complete
        # even when the provider is no longer running.
        queued = {job.events[0].seq: i for i, (_, _, job) in enumerate(app.pending)
                  if type(job) is ContextQuestion and job.events[0].key == key}
        # Which facts were sent is not decided by a model's NEW/EDIT label.
        # Walk in admission order. Drop derived text even several links on,
        # but keep independently addressable, already delivered user tasks.
        tainted = {number}
        for n, turn in stream.items():
            if n == number or turn.borrowed not in tainted:
                continue
            if n in queued and turn.state == "running" and not turn.explicit and not turn.bound:
                # Keep only the original owner turn. Never substitute another
                # reference. EDIT without a target and ASK require clarification.
                i = queued[n]
                priority, order, job = app.pending[i]
                app.pending[i] = priority, order, replace(job, reference=None, question="", received="")
                turn.reference = turn.borrowed = None
                turn.candidates = tuple(k for k in turn.candidates if k not in tainted)
                continue
            tainted.add(n)
            turn.borrowed = None
            turn.delivered = ""
            if turn.state == "sent":
                turn.reference = None
            elif turn.state in ("ask", "asking"):
                turn.reference = None
            else:
                affected.append(n)
                gone.add(n)
        for n in gone:
            self._remove(app, key, n)
        app._drop_unstarted(app._ordinary.obsolete)
        for n in affected:
            app.emit(at, "notice", "上下文已失效", f"提问 {n} 引用了已撤回内容，未继续。请单独重问。")

    def control(self, app, event):
        """Return a consumed flag and an optional fresh request for explicit disambiguation."""
        text, key = event.value, event.key
        if text == "清空对话":
            for n in list(app._ordinary.current.get(key, {})):
                app._ordinary.retire(key, n)
            self.streams.pop(key, None)
            app._drop_unstarted(app._ordinary.obsolete)
            app.emit(event.at, "notice", "对话已清空",
                     "本入口不再沿用此前对话，未交付的普通答复已撤回。提醒设置与既有记录未变。")
            return True, None
        if not _CHOICE.match(text):
            return False, None
        stream = self.streams.get(key, {})
        if restore := _RESTORE.fullmatch(text):
            turn = stream.get(int(restore[1]))
            if turn and turn.hidden and turn.state in ("ready", "running"):
                turn.hidden = False
                app.emit(event.at, "notice", "保留提问", f"已恢复提问 {turn.number}，等待原答复。")
                return True, None
        elif choice := _PICK.fullmatch(text) or _NEW.fullmatch(text):
            turn = stream.get(int(choice[1]))
            ref = int(choice[2]) if choice.lastindex == 2 else None
            if (turn and turn.state == "ask" and turn.until is not None
                    and event.at <= app.source.clock() < turn.until
                    and (ref is None or ref in turn.offered and self._eligible(stream.get(ref)))):
                self._remove(app, key, turn.number)
                app._drop_unstarted(app._ordinary.obsolete)
                return True, (replace(event, value=turn.question), ref)
        app.emit(event.at, "notice", "未更改",
                 "选择未生效。请核对本入口的题号与时限。若已过期，用 /撤 待确认题号 放弃该请求。")
        return True, None

    @staticmethod
    def _recent(stream):
        return tuple(n for n, t in stream.items()
                     if not t.hidden and t.state not in ("ask", "asking"))[-HISTORY:]

    def editable(self, event):
        stream = self.streams.get(event.key, {})
        target = stream.get(event.request)
        if (not self._eligible(target) or target.state != "sent" or not target.delivered
                or self.paused(event.key, event.request) or event.request not in self._recent(stream)
                or conversation_control(event.value)):
            return False
        return not any(child.bound and child.reference == event.request
                       and child.state in ("ready", "running") for child in stream.values())

    def editable_targets(self, event):
        """Use the same selection check for hints. Never create a job or expose draft text."""
        return tuple(n for n in self._recent(self.streams.get(event.key, {}))
                     if self.editable(replace(event, request=n)))

    def prepare(self, app, job, *, independent=False, selected=None):
        event = job.events[0]
        stream = self.streams.setdefault(event.key, {})
        if selected is None:
            active = () if independent else self._recent(stream)
        else:
            active = (selected,)
        turn = _Turn(event.key, event.seq, event.value, active, bound=type(event) is _AnswerEdit)
        stream[event.seq] = turn
        if not active:
            return job
        prior = {n: stream[n].question[:MAX_BYTES] for n in active}
        ref = selected if selected is not None else candidate(prior, event.value)
        if ref not in active:
            ref = None
        if ref is not None and len(stream[ref].question.encode()) > MAX_BYTES:
            ref = None
        turn.reference = turn.borrowed = ref
        turn.explicit = selected is not None
        previous = stream[ref] if ref is not None else None
        visible = previous.delivered if previous else ""
        if previous and not visible and previous.state == "sent":
            visible = "此处不提供以前的答复。"
        return ContextQuestion("chat", job.ready, job.events, reference=ref,
                               question=previous.question if previous else "",
                               received=visible)

    def reject(self, app, event, at):
        stream = self.streams.get(event.key, {})
        turn = stream.get(event.seq)
        if not turn:
            return
        if turn.candidates and turn.state == "running" and not turn.bound:
            app._ordinary.remember(event)
            self._ask(turn)
        elif turn.state == "running":
            self._remove(app, event.key, event.seq)

    def finish(self, app, job, start, end, reply):
        event = job.events[0]
        stream = self.streams[event.key]
        turn = stream[event.seq]
        app.record_call(job, start, end, reply.usage, reply.finish_reason)
        if turn.state != "running":
            app.out["calls"][-1]["late"] = True
            return
        if isinstance(job, ContextQuestion):
            turn.truncated = reply.finish_reason == "length"
            action, reply = job.decode(reply)
            if turn.bound and action != "EDIT":
                self._ask(turn)
                return
            if turn.explicit and action == "NEW":
                action = "EDIT"
            if action == "ASK" or (action == "EDIT" and turn.reference is None):
                if reply is None:
                    app.out["calls"][-1]["no_draft"] = True
                self._ask(turn)
                return
            if action == "EDIT":
                turn.correction = True
            else:
                # A new, independent request isn't a child of a suggested reference.
                turn.reference = None
        turn.pending = (job, start, reply)
        turn.state = "ready"

    def _next(self):
        # Until a newer, related request has settled, never publish an older
        # answer as current. An unrelated owner key must not block this one.
        deadline = None
        for stream in self.streams.values():
            # Commit references in owner order before exposing choices.
            # Settling an edit does not release its draft for delivery.
            for n, turn in stream.items():
                if turn.state == "asking":
                    return 0, turn, "ask"
                if turn.state == "ready" and turn.correction:
                    earlier = stream.get(turn.reference)
                    # An edit cannot publish or suppress anything until the
                    # proposed target itself is settled and still addressable.
                    if self._eligible(earlier):
                        if not self.paused(turn.key, n) and not self.paused(turn.key, turn.reference):
                            return 0, turn, "correction"
                    elif not earlier or earlier.hidden or earlier.state in ("ask", "asking"):
                        return 0, turn, "ask"
            blocked = set()
            for n, turn in reversed(stream.items()):
                if turn.correction:
                    blocked.add(turn.reference)
                    continue
                if turn.state == "running" and turn.candidates and not turn.waiting_notice:
                    if any(i in stream and stream[i].state == "ready" and not stream[i].hidden
                           for i in turn.candidates):
                        if turn.until is None:
                            turn.until = self.clock() + self.wait_ms
                        if deadline is None or turn.until < deadline[0]:
                            deadline = turn.until, turn, "progress"
                if turn.state in ("running", "ask"):
                    blocked.update(turn.candidates)
                if (turn.state == "ready" and not turn.hidden and n not in blocked
                        and not self.paused(turn.key, n)):
                    return 0, turn, "answer"
        return deadline or (None, None, None)

    def timer(self):
        return self._next()[0]

    def flush(self, app):
        deadline, turn, action = self._next()
        if turn is None:
            return
        now, pending = app.source.read_boundary()
        if deadline > now or any(e.source in ("chat", "control") and e.key == turn.key
                                 and e.at <= now for e in pending):
            return
        stream = self.streams[turn.key]
        n = turn.number
        if action == "progress":
            # A slow call is not an ambiguous intent. Keep the original
            # deferral and let the owner withdraw without paying for a retry.
            turn.waiting_notice = True
            command = f"/撤 {n}"
            app._conversation_note(now, "仍在处理",
                f"提问 {n} 尚未完成。相关答复暂缓，不用重复提交。若要放弃本题，可输入 {command}。",
                n, (), (command,), turn.key)
        elif action == "ask":
            if turn.bound:
                # A failed edit must not be retried as an independent task.
                self._remove(app, turn.key, n)
                cause = "超出输出长度，未交付残稿。可缩短要求后再试。" if turn.truncated else "未能修改所选答复。请核对后再试。"
                app._conversation_note(now, "未更改", f"提问 {n} {cause}",
                                       n, (), (), turn.key)
                return
            self._ask(turn)
            turn.state = "ask"
            turn.until = now + 60_000
            ids = tuple(i for i in turn.candidates if self._eligible(stream.get(i)))
            # A temporarily ineligible choice must not release its draft.
            turn.offered = ids
            options = tuple(f"接着改 {n} {i}" for i in ids) + (f"单独答 {n}",)
            labels = "、".join(f"{i}（{stream[i].question[:28]}）" for i in ids)
            text = (f"提问 {n} 要改哪一项？" + (f"可选 {labels}。" if ids else "") +
                    "没有确定对象，相关答复暂缓。请在一分钟内选择 " + " 或 ".join(options) +
                    f"。也可输入 /撤 {n} 放弃本次提问，过期后仍可撤回。")
            if turn.truncated:
                text = (f"提问 {n} 超出输出长度，未交付残稿。可缩短要求后重新提问。"
                        "如需重新请求，请选择 " + " 或 ".join(options) + f"。也可输入 /撤 {n} 放弃本次提问。")
            app._conversation_note(now, "待确认", text, n, ids, options, turn.key)
        elif action == "correction":
            old = stream.get(turn.reference)
            if not self._eligible(old):
                self._ask(turn)
                return
            turn.correction = False
            old.hidden = True
            waiting = old.state != "sent"
            options = (f"另取提问 {old.number}",) if waiting else ()
            text = (f"提问 {n} 修改的是你选的提问 {old.number}。" if turn.bound else
                    f"把提问 {n} 理解为对提问 {old.number} 的修改。")
            if waiting:
                text += f"前一题暂不发出。如需两份，输入 {options[0]}。"
            app._conversation_note(now, "更正", text, n, (old.number,), options, turn.key)
        else:
            job, start, reply = turn.pending
            visible = app._commit_question(job, start, now, reply)
            turn.pending = None
            turn.state = "sent"
            if len(visible.encode()) <= MAX_BYTES:
                turn.delivered = visible

    def summary(self):
        turns = [t for stream in self.streams.values() for t in stream.values()]
        return dict(pending_confirmation=sum(t.state in ("ask", "asking") for t in turns),
                    held=sum(t.pending is not None for t in turns))
