"""Opt-in literal topics for unassigned group letters, scoped to one live hub."""
from contextlib import nullcontext
from dataclasses import dataclass, replace
import re
from json import dumps

from .domain import Event
from .hub import EventHub, _Unavailable
from .mailboxes import _Unresolved
from .session import Message, OwnerInput, Session, _LiveRoute
from .owner import (ONCE_TEXT, _LiteralQuestion, _OwnerLookup, _WorkTurn, _line,
                    meter_read, once_term, user_turn)
from .conversation import conversation_control
from .questions import HELD_PAGE, parse_edit, pause_request
from .recovery import RecoveryState
from .receipt_status import checked_status
from .catalogue import _parts as catalogue_parts, may_ask_condition
from .reading_amend import ASK_AGAIN, amend
from .readings import Readings
from .watch_preferences import WatchPreferences
from .reading_intent import fact_request, reading_hint
from .topic_intent import MeasurementIntent
from .mail_selection import match_status
from .topic_intent import TopicNames, TopicIntent, TopicDecision, Guide, COMMANDS, REVERSE, FORM, QUOTE, _contains
from .topic_change import (LIMIT, Selection, TopicSettings, TopicClarification, TopicOptions,
                           propose, substitute)
from .topic_rule import direct as direct_topic
from .topic_scope import review as review_topic
from .work_first import WorkFirst
from .work import MODES, Work, WorkIntent, direct as work_command


def _valid(box, source, term):
    return (type(source) is str and source in box.feeds and source not in box.watches
            and source not in box.comparisons
            and type(term) is str and term == term.strip() and term.isprintable()
            and 2 <= len(term) <= 64 and not set("「」").intersection(term))


@dataclass(frozen=True)
class _TopicTurn(Event):
    origin: str = ""
    term: str = ""
    page: int = 1
    old: str = ""
    expected_revision: int | None = None


class FocusOwner(OwnerInput):
    """Only pass this endpoint to the authenticated owner. Never relay mail here."""
    def submit(self, seq, text, *, issued=None, timeout=1.0):
        """One trusted keyboard with the same controls as OwnerInput.post.

        "问 " selects ordinary Q&A. Pass a multiline question in one call.
        Only its first line is classified. No mutations through that prefix. Other
        unrecognized text stays in the work view, where a model may suggest
        an operation but cannot apply it. Hosts retain their own source/exit UI.
        """
        if type(text) is str and len(text) <= 2000 and text.startswith("问 ") and "\n" in text:
            return self.ask_text(seq, text[2:], issued=issued, timeout=timeout)
        return self._submit(seq, _line(text), issued=issued, timeout=timeout)

    def ask_text(self, seq, text, *, issued=None, timeout=1.0):
        """One standalone task without the '问 ' prefix. Never split its body."""
        if type(text) is not str or len(text) > 1998:
            raise ValueError("请提交至多 1998 字的独立问题。")
        body = text.replace("\r\n", "\n")
        _line(body.replace("\n", " "))  # Validate visible text, preserve original spacing.
        first = _line(body.partition("\n")[0])
        return self._submit(seq, "问 " + first, body=body, issued=issued, timeout=timeout)

    def _submit(self, seq, line, *, issued, timeout, body=None):
        opts = dict(issued=issued, timeout=timeout)
        if line.partition(" ")[0] == "改答":
            return self.edit_line(seq, line, **opts)

        question = line.startswith("问 ")
        raw = line[2:].strip() if question else line
        kind, value = user_turn(raw)
        lookup = value.startswith(ONCE_TEXT) or once_term(value) is not None
        edit = (parse_edit(value) is not None or pause_request(value)
                or conversation_control(value) or HELD_PAGE.fullmatch(value))
        if question:
            if kind == "control" or lookup or edit or value.partition(" ")[0] == "改答":
                raise ValueError("“问 ”用于普通问题。操作、改答或一次查阅请单独输入。")
            if body is not None:
                if (RecoveryState.recognizes(value) or meter_read(value)
                        or work_command(value, literal_head="\n" in body)
                        or value in COMMANDS or FORM.fullmatch(value)):
                    raise ValueError("查询或操作请单独输入。首行请写普通问题。")
                event = _LiteralQuestion(self.box.clock(), "chat", self.key, seq, body, issued)
                return self.box._admit(event, timeout, ordered=True)
            return self.post(seq, raw, **opts)
        if lookup:
            return self.post_once(seq, raw, **opts)
        if kind == "control":
            return self.post(seq, raw, **opts)
        if work_command(value) or value in COMMANDS or FORM.fullmatch(value):
            return self.work(seq, value, **opts)
        # A general settings question may contain a specific monitor subject.
        # Only the authenticated work consumer has the bound public catalogue.
        intent = RecoveryState().intent(value)
        if edit or (intent is not None and not (intent == "settings" and may_ask_condition(value))):
            return self.post(seq, raw, **opts)
        return self.work(seq, value, **opts)

    def _turn(self, seq, op, source="", term="", page=1, *, revision=None):
        if op in ("follow", "unfollow") and not _valid(self.box, source, term):
            raise ValueError("请选择已绑定的非数值来源和 2 到 64 字的可见原词。")
        if type(page) is not int or not 1 <= page <= 999999:
            raise ValueError("关注页码从 1 开始。")
        move = _TopicTurn(self.box.clock(), "chat", self.key, seq, op, origin=source,
                          term=term, page=page, expected_revision=revision)
        return self.box._admit(move, 1.0, ordered=True)

    def follow(self, seq, source, term):
        return self._turn(seq, "follow", source, term)

    def unfollow(self, seq, source, term):
        return self._turn(seq, "unfollow", source, term)

    def replace(self, seq, source, old, new, *, expected_revision):
        """Use the revision of a TopicSettings receipt in this same live session."""
        if not _valid(self.box, source, old) or not _valid(self.box, source, new):
            raise ValueError("请选择同一来源和两个有效原词。")
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("请提供上次收到的关注设置版本。")
        event = _TopicTurn(self.box.clock(), "chat", self.key, seq, "replace",
                           origin=source, term=new, old=old, expected_revision=expected_revision)
        return self.box._admit(event, 1.0, ordered=True)

    def select(self, seq, request, term):
        """Select one literal from the previous owner turn. This cannot change a setting."""
        if (type(request) is not int or not 1 <= request < 10**16
                or type(term) is not str or not 2 <= len(term) <= 64
                or not term.isprintable() or term.strip() != term or set("「」").intersection(term)):
            raise ValueError("请从本人刚才的原句中选一段 2 至 64 字的连续原词。")
        return self.work(seq, f"选词 {request}「{term}」")

    def clear(self, seq):
        return self._turn(seq, "clear")

    def undo(self, seq, *, expected_revision=None):
        """After a non-change review the target and pass its same-session revision."""
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision < 0):
            raise ValueError("请提供本次会话的关注设置版本。")
        return self._turn(seq, "undo", revision=expected_revision)

    def settings(self, seq):
        return self._turn(seq, "settings")

    def show(self, seq, page=1):
        return self._turn(seq, "show", page=page)


class _TopicWork(Work):
    """Keep existing work and topic commands in one owner queue."""
    _suggestion = None
    _selection = None

    @staticmethod
    def _present(app, choice, note):
        # A queued next turn cannot answer this notice, even in the same ms.
        # Snapshot at handoff, never hold the queue lock across receiver code.
        current = (app._next_turn_clear(choice.key)
                   and app.source._work_handoff(choice.key, choice.request))
        app._deliver(note)
        return choice if current else None

    def _clarify(self, app, event, at, reason=""):
        names = app.topic_names
        masked = names.mask(event.value)
        if (not masked or len(event.value)>160 or masked.count("<来源>")!=1
                or not 0 <= at-event.at < 60_000):
            names.help(app, event, at)
            return
        left, right = masked.split("<来源>")
        source = names.subject(event.value, masked)
        if source is None:
            names.help(app, event, at)
            return
        active = tuple(t for s,t in app.topics if s==source)
        original = "、".join(f"「{t}」" for t in active) if active else "无"
        text = (reason + f"{names.display[source]} 当前关注为{original}。"
                f"请明确来源和原词。下一句可输入 选词 {event.seq}「原词」"
                "，把括号中内容换成你刚才说的连续原词，再核对要做的操作。"
                "一分钟有效。仅支持按原词关注，不能同时限定时段、到期或其他条件。未读取来信，未改设置。")
        choice = Selection(event.key, event.seq, at, app.state._read_epoch,
                           app.topic_revision, source, (left, right))
        note = TopicClarification(at, "notice", "请核对关注范围", text, app.admitted,
                                  event.seq, source, app.topic_revision, active)
        self._selection = self._present(app, choice, note)

    def options(self, app, event, at, reason):
        if type(event) is _WorkTurn and app.topic_names.mask(event.value):
            return self._clarify(app, event, at, reason)
        if type(event) is _WorkTurn:
            q = app._ordinary
            ids = sorted(n for k, n in q.unwritten
                         if k == event.key and n < event.seq and not q.paused(k, n))
            if ids:
                # A desk question may be about a running answer. The same
                # owner can name it locally. Never hold it just in case.
                targets = tuple(ids[-4:])
                choices = tuple(f"暂存提问 {n}" for n in targets)
                text = (reason + "如果要先拦住其中一份答复，可输入 " + "、".join(choices)
                        + "。当前仍在处理，未撤回。另问一件请用“问 ”加问题。")
                app._conversation_note(at, "提问处理中", text, event.seq, targets, choices, event.key)
                return
        if type(event) is _WorkTurn and app.readings.clarify(app, event.value, request=event):
            self._teachable = self._offered = None
            return
        return super().options(app, event, at, reason)

    def suggest_subject(self, app, event):
        # Existing source, measurement and unfinished question menus have
        # priority. Do not borrow a secondary meaning from a topic name.
        if (not app.preview_topics or app.topic_names.mask(event.value)
                or app.readings.related(event.value)
                or any(k == event.key and n < event.seq and not app._ordinary.paused(k, n)
                       for k, n in app._ordinary.unwritten)):
            return False
        return super().suggest_subject(app, event)

    def review_followup(self, app, event):
        # Host opt-in for proofreading. Only a directly adjacent unrecognized
        # work turn from the same authenticated port can reserve one answer.
        # A separate question, explicit lookup, learned alias, known setting
        # or source-specific request has already chosen another path.
        if not app.review_pending or app.topic_names.mask(event.value):
            return False
        q = app._ordinary
        n = q.previous
        if not n or {i for k, i in q.unwritten if k == event.key} != {n} or not q.pin(event, n):
            return False
        app._conversation_note(event.at, "插话待核对",
            f"按你的选择先暂存提问 {n}。还没判断这句话的意思，也没交给模型。"
            f"直接交付请选“保留提问 {n}”，作废请选“/撤 {n}”。另问一件请用“问 ”加问题。",
            event.seq, (n,), (f"保留提问 {n}", f"/撤 {n}"), event.key)
        return True

    @staticmethod
    def _operation(app, label):
        return (work_command(label) or label in COMMANDS or label == "监测设置"
                or re.fullmatch(r"F[1-9][0-9]*", label)
                or app.watch_preferences.is_control(label))

    def changed(self, app, event):
        answered, app.readings.answered = app.readings.answered, None
        menu, app.readings.pending = app.readings.pending, None
        previous, self._suggestion = self._suggestion, None
        selection, self._selection = self._selection, None
        once = type(event) is _OwnerLookup
        direct = type(event) is _WorkTurn
        if direct and app.readings.is_reply(event, menu):
            # An offered public label is not permission to issue a homonymous
            # inbox, monitoring or topic operation. Do not guess either way,
            # even if the proposed reading just became unavailable.
            label = event.value.rstrip("。")
            if self._operation(app, label):
                self._retire(app, event)
                query = "条件 M号" if menu[-1] == "condition" else "查读数 M号"
                app.emit(event.at, "notice", "请明确用途",
                         f"这个名称也是操作指令。要选测点请用“{query}”，要执行指令请再说一次。未读取或修改。")
                return True
        if once or direct:
            pattern = r"只查一次来信 F([1-9][0-9]{0,9})[。]?" if once else r"F([1-9][0-9]{0,9})[。]?"
            if ref := re.fullmatch(pattern,event.value):
                self._retire(app,event)
                if once:
                    app._private_next.add(event.key)
                app.lookup_topic(int(ref[1]),once=once)
                return True
        if once:
            term = once_term(event.value)
            if type(term) is str and any(t == term for _, t in app.topics):
                self._retire(app,event)
                app._private_next.add(event.key)
                app.lookup_exact(term)
                return True
        if not direct:
            result = super().changed(app,event)
            if type(event) is _TopicTurn:
                return app.apply_topic(event, event.value, event.origin, event.term, page=event.page,
                                       replace_old=event.old, revision=event.expected_revision)
            return result
        if event.value.startswith("选词"):
            app._undo_review = True
            self._retire(app, event)
            now = app.source.clock()
            app.state.expire(now)
            pair = selection and selection.pick(event, now, app.state._read_epoch, app.topic_revision)
            if pair:
                action = "unfollow" if pair in app.topics else "follow"
                self._offer(app, event, now, action, pair, neutral=True)
            else:
                app.emit(now, "notice", "关注未变", "选词未生效。请在原入口及时选择刚才原句中的唯一连续原词。")
            return True
        if event.value.startswith(("采用关注", "追加关注", "替换关注")):
            app._undo_review = True
            self._retire(app, event)
            now = app.source.clock()
            app.state.expire(now)
            choice = previous and previous.selected(event, now, app.state._read_epoch,
                                                    app.topic_revision, app.topics)
            if choice:
                return app.apply_topic(event, choice.action, choice.source, choice.term,
                                       replace_old=choice.old, revision=previous.revision)
            app.emit(now, "notice", "关注未变",
                     "建议无效。请在同一入口的下一句、一分钟内明确选择提示中的一项。")
            return True
        if event.value.startswith(REVERSE["undo"] + " "):
            self._retire(app, event)
            target = re.fullmatch(r"版本([1-9][0-9]{0,15})[。]?", event.value.partition(" ")[2].strip())
            return app.apply_topic(event, "undo", revision=int(target[1]) if target else -1)
        if page := re.fullmatch(r"查看关注 +([1-9][0-9]{0,5})",event.value):
            self._retire(app,event)
            return app.apply_topic(event,"show",page=int(page[1]))
        names = app.topic_names
        command = names.literal(event.value)
        if command:
            action,origin,term = command
            self._retire(app,event)
            return app.apply_topic(event,action,origin,term)
        if work_command(event.value):
            return super().changed(app,event)
        setting = app.watch_preferences.apply(app, event.value)
        if setting is not None:
            self._retire(app, event)
            app.emit(event.at, "notice", "监测设置", setting)
            return True
        if event.value == "监测设置":
            self._retire(app, event)
            app.emit(event.at, "notice", "监测设置", app.monitor_settings())
            return True
        if once_term(event.value) is not None or event.value.startswith("只查一次来信"):
            self._retire(app,event)
            app.emit(event.at,"notice","关注复查","未读取正文。请使用本人的一次查阅入口。")
            return True
        # Only authenticated work turns reach here. Never parse an ordinary
        # question, a received notification or a model proposal as a read.
        request = app.readings.select(app, event, menu) or fact_request(
            event.value, app.readings.captions, app.readings.watches)
        if request:
            self._retire(app, event)
            return app.readings.show(app, request.number, choices=request.choices,
                                     request=event, purpose=request.purpose, named=request.named)
        if (may_ask_condition(event.value) and not names.mask(event.value)
                and RecoveryState().intent(event.value) == "settings"):
            # No registered subject. Fall back to scope, never external interpretation.
            self._retire(app, event)
            app.state.expire(event.at)
            app.emit(event.at, "notice", "提醒设置", app.state.settings())
            return True
        if answered is not None and menu is None:
            now = app.source.clock()
            app.state.expire(now)
            change = amend(answered, event, now, app.state._read_epoch,
                           app.readings.captions, app.readings.watches, reserved=app._reading_commands)
            if change is not None:
                self._retire(app, event)
                if change is ASK_AGAIN:
                    app.emit(now, "notice", "请明确改口",
                             "未读取或修改。请写完整问题，或输入“查读数 M号”或“条件 M号”。")
                    return True
                # A replacement does not itself open another short-lived turn.
                return app.readings.show(app, change.number, purpose=change.purpose)
        masked = names.mask(event.value)
        unbound = masked is None or FORM.fullmatch(event.value)
        if masked or unbound:
            # This local branch may clarify, reject or suggest; only a commit disarms review.
            app._undo_review = True
        if unbound:
            # A command with an unbound name is never sent for approximation.
            self._retire(app,event)
            names.help(app,event,event.at)
            return True
        request = direct_topic(names, event.value, app.instant_topics)
        if request:
            self._retire(app, event)
            return app.apply_topic(event, *request)
        source = names.subject(event.value, masked)
        if source in app.instant_topics:
            draft = review_topic(names, source, event.value, masked, app.topics)
            if draft is not None:
                self._retire(app, event)
                at = app.source.clock()
                if draft.kind == "ask":
                    self._clarify(app, event, at, draft.question)
                elif draft.kind in ("status", "unchanged"):
                    active = tuple(t for s, t in app.topics if s == source)
                    terms = "、".join(f"「{t}」" for t in active) or "无"
                    msg = f"{names.display[source]} 当前关注为{terms}。未变更设置，未读取来信。"
                    if not app._enabled():
                        msg += "当前来信提醒未开启。"
                    app.emit(at, "notice", "来源关注设置", msg)
                else:
                    self._offer(app, event, at, draft.kind, (source, draft.term))
                return True
        # A literal span and an unambiguous source already suffice for a
        # local, explicitly neutral choice. No model decides which scope to drop.
        pair = names.quoted_target(event.value, app.topics)
        if pair:
            self._retire(app,event)
            action = "unfollow" if pair in app.topics else "follow"
            self._offer(app,event,app.source.clock(),action,pair,neutral=True)
            return True
        if not masked and any(work_command(term) or term in COMMANDS
                              for quoted in QUOTE.finditer(event.value)
                              for term in quoted.groups() if term):
            self._retire(app, event)
            app.emit(event.at, "notice", "引文待核对",
                     "引号里的指令没有执行。若只讨论或翻译，请在整句前加“问 ”。要操作请单独输入指令。")
            return True
        if masked and (not self.suggest or app._zero_chat):
            self._retire(app,event)
            self._clarify(app, event, app.source.clock())
            return True
        result = super().changed(app,event)
        if isinstance(result,WorkIntent):
            if not masked and reading_hint(event.value, app.readings.captions):
                return MeasurementIntent(result.kind, result.ready, result.events)
            return TopicIntent(result.kind,result.ready,result.events,masked=masked,
                               measures=bool(app.readings.captions))
        return result

    def _retire(self,app,event):
        # A local choice supersedes any proposal, but not ordinary independent work.
        if self.current:
            app._drop_unstarted(lambda job:isinstance(job,WorkIntent))
            self.current = None
        self._teachable = None
        app._private_next.discard(event.key)
        app.state.expire(event.at)

    def _offer(self,app,e,at,action,pair=None,*,neutral=False):
        if action in ("follow", "unfollow", "clear"):
            app._undo_review = True
        if pair:
            self._selection = None
            source, term = pair
            proposal = propose(e, at, app.state._read_epoch, app.topic_revision, app.topics,
                               action, pair, app.topic_names.display[source])
            if proposal is None:
                app.emit(at, "notice", "关注未变", "该操作不适用于当前范围。可输入 关注设置 核对。")
                return
            self._suggestion = self._present(app, proposal, proposal.message(app.admitted, neutral))
            return
        app.offer_work(at, e.seq, "请核对建议。仅限本次会话的关注。未改设置，未读取原文。",
                       (REVERSE[action],), label="关注待确认")

    def _guide(self, app, e, at, proposal):
        # A hint can never look up a record or silently change the quiet mode.
        if proposal.action.startswith("measure_") and app.readings.captions:
            if proposal.action == "measure_policy":
                app.readings.clarify(app, e.value, suggested=True, purpose="condition")
            else:
                app.readings.clarify(app, e.value, suggested=True)
        elif proposal.action == "find_original":
            search = proposal.search(e.value)
            if not app.state.mail_allowed:
                app.emit(at, "notice", "查阅未执行", "来信查阅当前不可用。未读取原件，未改设置。")
            elif search:
                app.offer_work(at, e.seq, "要用这段原词查本轮本人来信吗？尚未读取原文。",
                               (search,), label="查阅待确认")
            else:
                app.offer_work(at, e.seq, "你指哪一封？可用“查来信 关键词”找原件，或先选列表。尚未读取原文。",
                               ("回查来信", "查看待办", "查看关注"), label="请指定来信")
        elif proposal.action == "read_policy":
            info = MODES[self.mode] + "。仅影响事项主动提醒，未修改。"
            if not app.state.mail_allowed:
                info += "总设置仍禁止来信。"
            if app.monitor_rules:
                info += "如需查看公开监测条件，请输入“监测设置”。"
            app.offer_work(at, e.seq, info, ("事项设置",))
        elif proposal.action == "explain_policy":
            app.offer_work(at, e.seq, "“只提醒急事”让普通事项安静，急事和已收事项的更正仍会提醒。"
                           "“暂停事项提醒”会停掉事项弹窗，包括急事和更正，仍可主动查看有权查的待办。"
                           "来信查阅权限另计。未修改。", ("事项设置", "查看待办"), label="设置说明")
        else:
            app.offer_work(at, e.seq, "你希望哪些事项打扰你，持续到什么时候？目前事项设置会保留到再次修改或会话结束，"
                           "不支持按时自动恢复。未改动。", ("事项设置", "关注设置"), label="请明确范围")

    def finish(self,app,job,end,reply):
        if not isinstance(job,(TopicIntent, MeasurementIntent)):
            return super().finish(app,job,end,reply)
        e = job.events[0]
        if not self.current or self.current[:2]!=(e.key,e.seq):
            app.out["calls"][-1]["superseded"] = True
            return
        if isinstance(job, MeasurementIntent):
            epoch = self.current[-1]
            self.current = self._teachable = None
            app.state.expire(end)
            if epoch != app.state._read_epoch or not 0 <= end-e.at < 60_000:
                app.emit(end, "notice", "核对已失效", "没有读取或改动。请重新说明希望查询的对象。")
                return
            return app.readings.clarify(app, e.value, purpose=job.decision(reply))
        proposal = TopicIntent.decision(reply)
        if job.masked and (self.current[-1] != app.state._read_epoch or end-e.at >= 60_000):
            self.current = self._teachable = self._selection = None
            app.emit(end, "notice", "关注请求已失效", "没有改动。请重新指定范围。")
            return
        if job.masked and proposal is not None:
            valid = (isinstance(proposal,TopicDecision) and proposal.action in ("follow","unfollow")
                     and proposal.term and proposal.term in job.masked)
            if not valid:
                self.current = self._teachable = None
                app.state.expire(end)
                self._clarify(app, e, end)
                return
        if proposal is None or isinstance(proposal,str):
            mapped = None if proposal is None else replace(reply,text=dumps({"intent":proposal}))
            return super().finish(app,job,end,mapped)
        epoch = self.current[-1]
        self.current = self._teachable = None
        app.state.expire(end)
        if epoch!=app.state._read_epoch or end-e.at>=60_000:
            app.emit(end,"notice","关注请求已失效","没有改动。请重新指定范围。")
            return
        if isinstance(proposal, Guide):
            return self._guide(app, e, end, proposal)
        # A plausible verb without a verified subscription object can steer
        # an owner toward a destructive change on an unrelated request.
        # Keep exact local commands. Never derive global removal from a model.
        if proposal.action in ("undo", "clear"):
            app.emit(end, "notice", "未执行操作",
                     "没有改动。要核对本次会话的关注范围，可输入 关注设置。")
            return
        if proposal.action in ("follow","unfollow"):
            pair = app.topic_names.grounded(e.value,proposal.term)
            if not pair:
                self._clarify(app, e, end)
                return
        else:
            if proposal.term:
                app.topic_names.help(app,e,end)
                return
            pair = None
        self._offer(app,e,end,proposal.action,pair)


@dataclass(frozen=True)
class TopicReceipt(Message):
    """A session-local receipt. It contains no host record or account identifier."""
    reference: str
    status: str
    previous: str | None = None


@dataclass(frozen=True)
class LocalTopicReceipt(TopicReceipt, _LiveRoute):
    """A synchronous lookup through a live owner port, retaining the F reference."""


@dataclass(frozen=True)
class _LocalSettings(TopicSettings, _LiveRoute):
    pass


@dataclass(frozen=True)
class _LocalOptions(TopicOptions, _LiveRoute):
    pass


@dataclass(frozen=True)
class _LocalClarification(TopicClarification, _LiveRoute):
    pass


@dataclass(frozen=True)
class TopicAccess:
    """Trusted host only. No body, credential or user-visible identifier."""
    person: str
    source: str
    key: str
    version: int
    purposes: frozenset[str]


class FocusSession(WorkFirst, Session):
    """Keep unresolved rows outside assigned work, direct mentions and model inputs."""
    _work_class = _TopicWork
    _local_turns = Session._local_turns + (_TopicTurn,)
    _local_types = {**Session._local_types, TopicReceipt: LocalTopicReceipt,
                    TopicSettings: _LocalSettings, TopicOptions: _LocalOptions,
                    TopicClarification: _LocalClarification}

    def __init__(self, source, *args, track_mail=True, work="local", source_labels=None,
                 topic_gate=None, topic_outcomes=(), status_sources=(), review_pending=False,
                 readings=(), resume_summary=True, instant_topics=(), **kwargs):
        """A concurrent host can provide topic_gate(access), a context manager.

        instant_topics opts in specific feed IDs to immediate changes
        on a single literal quoted word at the authenticated keyboard.
        It never grants access to the document or changes other sources.

        Verify its immutable version and ALL requested grants together. Yield
        True while the synchronous receiver writes under that protection.
        Yield False to decline. Never wait for another hub action under a lock.
        Without a gate the host must serialize changes through the final write.
        For status_sources the same gate also checks the exact version for
        measured R alerts, recoveries and explicit task outcomes. Captions
        must be public. Private limits require a current reading grant on
        a specific target, unless the host opted in via EventHub.public_rules.
        readings is a fixed list of public (source, key, caption) targets.
        A None key requires one unique accepted key for that source. Reading
        a measurement always requires the trusted gate, read and status.
        With topic_outcomes and a gate, resume_summary can append a single
        checked status for a previously acknowledged F to a resume command.
        Set it to False for a strictly forward-only control receipt.
        review_pending is an explicit user preference for a single unfinished
        question followed by an unrecognized work turn. No model decides
        whether to stop an answer. A normal new question always bypasses it.
        The host
        must bind the current version AND grants through the receiver write.
        For designated sources in topic_outcomes only, a confirmed terminal
        state can accompany an invalidation. Status, read, push and invalidate
        must all be granted for that exact version. Never infer it from prose.
        After a declined status, the host can receive a separate request for
        just a body-free invalidation. Check its version and grants anew.
        """
        if topic_gate is not None and not callable(topic_gate):
            raise TypeError("topic_gate 必须提供写出时的核验上下文。")
        self._topic_gate = topic_gate
        self.status_declined = 0
        self.topic_declined = 0
        if not isinstance(source, EventHub):
            raise TypeError("关注来信需要 EventHub")
        if kwargs.get("capture") or work is None:
            raise ValueError("关注视图需要事项模式。回放时请重投合成来源和本人操作，通用捕获不含原始来源。")
        super().__init__(source, *args, track_mail=track_mail, work=work, **kwargs)
        self.topic_names = TopicNames((k for k in source.feeds
                                       if k not in source.watches and k not in source.comparisons), source_labels)
        if isinstance(instant_topics, (str, bytes)):
            raise TypeError("请按来源代号集合开启即时关注。")
        self.instant_topics = frozenset(instant_topics)
        if not self.instant_topics.issubset(self.topic_names.ids):
            raise ValueError("只能对已绑定且可关注的来源开启即时关注。")
        if isinstance(status_sources, (str, bytes)):
            raise TypeError("请按来源代号集合启用状态披露。")
        self.status_sources = frozenset(status_sources)
        if not self.status_sources.issubset(source.feeds):
            raise ValueError("只能核对已绑定来源的状态。")
        self.monitor_rules = tuple(w.describe() for k, w in source.watches.items()
                                   if k in self.status_sources and k in source.public_rules)
        self.readings = Readings(source, readings)
        self.watch_preferences = WatchPreferences(source)
        self._reading_commands = frozenset(
            word for _, site, metric, _ in catalogue_parts(self.readings.captions, self.readings.watches)
            for word in (site, metric) if word and _TopicWork._operation(self, word))
        if type(review_pending) is not bool:
            raise TypeError("是否在未识别插话时暂存上一题须明确指定。")
        self.review_pending = review_pending
        if isinstance(topic_outcomes, (str, bytes)):
            raise TypeError("请用来源代号集合指定可告知最终状态的来源。")
        self._topic_outcomes = frozenset(topic_outcomes)
        if not self._topic_outcomes.issubset(self.topic_names.ids):
            raise ValueError("只为已绑定的可关注来源核对最终状态。")
        self.topics = ()
        self.topic_revision = 0
        self.undo_topics = None
        self._undo_review = False
        self._topic_queue = {}
        self._topic_seen = {}
        self._topic_serial = 0
        if type(resume_summary) is not bool:
            raise TypeError("恢复时是否核对一项旧提示须明确指定。")
        self.resume_summary = resume_summary
        self._resuming = False

    def _undo_preview(self, stale):
        effects = []
        for verb, left, right in (("移除", self.topics, self.undo_topics),
                                  ("恢复", self.undo_topics, self.topics)):
            pairs = [p for p in left if p not in right]
            if pairs:
                detail = ("、".join(f"{self.topic_names.display[s]}「{t}」" for s,t in pairs)
                          if self._enabled() else f" {len(pairs)} 项")
                effects.append(verb + detail)
        reason = "版本不符。" if stale else "最近的调整未生效。"
        return (reason + f"未撤销。若撤销版本{self.topic_revision}，将{'，'.join(effects)}。"
                f"确认请输入 {REVERSE['undo']} 版本{self.topic_revision}。")

    def apply_topic(self, event, action, source="", term="", *, page=1,
                    replace_old="", revision=None):
        """Consumer only, after accepting a trusted owner turn. Never a feed action."""
        self._private_next.discard(event.key)
        self.state.expire(event.at)
        old = new = self.topics
        pair = source, term
        if action == "show":
            self._show_topics(page)
            return True
        if action == "settings":
            msg = "本次关注" if old else "本次没有关注。"
        elif action in ("follow", "unfollow") and not _valid(self.source, source, term):
            msg = "未更改。请选择已绑定的非数值来源和 2 到 64 字的可见原词。"
        elif action == "replace":
            if (type(revision) is not int or revision != self.topic_revision
                    or not _valid(self.source, source, replace_old)
                    or not _valid(self.source, source, term)):
                msg = "未替换。请重新核对当前范围和版本。"
            elif changed := substitute(old, source, replace_old, term):
                new = changed
                msg = f"已替换。{source} 的「{replace_old}」已换成「{term}」，其他关注保留。"
            else:
                msg = "未替换。旧项不存在或新词已在当前关注中。"
        elif action == "follow" and pair not in old and len(old) < LIMIT:
            new = old + (pair,)
            msg = "已关注。只核对原文，不能据此确定经办人。"
        elif action == "unfollow" and pair in old:
            new = tuple(p for p in old if p != pair)
            msg = "已取消这项关注。"
        elif action == "clear" and old:
            new = ()
            msg = "已清空关注。"
        elif action == "undo" and self.undo_topics is not None:
            stale = revision is not None and (type(revision) is not int or revision != self.topic_revision)
            if stale or (revision is None and self._undo_review):
                self._undo_review = True
                msg = self._undo_preview(stale)
                self._deliver(TopicSettings(event.at, "notice", "核对撤销", msg, self.admitted,
                                            self.topic_revision, old))
                return True
            new = self.undo_topics
            msg = "已撤销上次关注设置。"
        else:
            msg = "关注未变。" if action != "follow" or pair in old else "已满 16 项，未新增。"
        if old == new and action in ("follow", "unfollow", "replace", "clear"):
            self._undo_review = True
        if old != new:
            self._undo_review = False
            self.undo_topics = None if action == "undo" else old
            self.topics = new
            self.topic_revision += 1
            # Dropping and re-adding the same term cannot revive a queued push.
            for key, terms in tuple(self._topic_queue.items()):
                self._topic_queue[key] = terms.intersection(new)
            for key, (seq, number, terms) in tuple(self._topic_seen.items()):
                keep = terms.intersection(new)
                if keep:
                    self._topic_seen[key] = seq, number, keep
                else:
                    del self._topic_seen[key]
        if new:
            msg += " " + "、".join(f"{s} {dumps(t, ensure_ascii=False)}" for s, t in new)
        if not self.state.mail_allowed:
            msg += " 当前来信已关闭。"
        self._deliver(TopicSettings(event.at, "notice", "关注设置", msg, self.admitted,
                                    self.topic_revision, new))
        return True

    def _enabled(self):
        # The global direct-only scope does not include group letters.
        return self.state.mail_allowed and "watch" in self.state.allowed

    def arrive(self, event):
        self._resuming = event.source == "control" and not self._enabled()
        try:
            super().arrive(event)
        finally:
            self._resuming = False
        if not self._enabled():
            self._topic_queue.clear()
        elif event.source == "inbox" and self.state.latest.get(("inbox", event.key)) is event:
            if event.key in self._topic_seen or (self.topics and type(event) is _Unresolved):
                self._topic_queue[event.key] = frozenset(self.topics)

    def emit(self, at, kind, label, text):
        if (kind == "control" and self._resuming and self._enabled()
                and self._topic_gate and self._topic_outcomes and self.resume_summary):
            note = Message(at, kind, label, text, self.admitted)
            if self._resume_topic(note):
                return
        super().emit(at, kind, label, text)

    def _resume_topic(self, note):
        """Append at most one checked status to the existing owner receipt.

        Never enumerate hidden rows, acquire multiple host gates together,
        or publish a replacement body. Leave unseen activity to explicit reads.
        """
        box = self.source
        _, pending = box.read_boundary()
        if any(e.source == "control" or type(e) in (_WorkTurn, _TopicTurn) for e in pending):
            return False
        prior = sorted(self._topic_seen.items(), key=lambda p: p[1][1], reverse=True)
        for key, (seq, number, terms) in prior:
            event = self.state.latest.get(("inbox", key))
            if (not event or event.seq == seq or not terms.intersection(self.topics)
                    or any(e.source == "inbox" and e.key == key for e in pending)):
                continue
            with box._lock:
                ref = box._origins.get(key)
            if not ref or ref[0] not in self._topic_outcomes:
                continue
            with box._state_lock:
                try:
                    if not self._permitted(key, event.seq, "invalidate"):
                        continue
                    row = box._live(ref)
                    outcome = self._outcome(ref, row, box.clock())
                    if outcome:
                        status = "来源确认该项已完成。" if outcome == "done" else "来源确认该项已取消。"
                    elif (self._evidence(event, terms.intersection(self.topics), True)
                          and box._permit(ref, row, "status")):
                        status = "该项仍有匹配，请输入 查看关注 核对最新原文。"
                    else:
                        status = ""
                except _Unavailable:
                    continue
            purposes = {"invalidate"}
            if status:
                purposes.update(("read", "status", "push"))
            request = TopicAccess(box.person, *ref, row.version, frozenset(purposes))
            hint = f"。仅核对一项，F{number} 已失效。" + (status or "当前结果未核实。")
            if self._checked_topic(request, replace(note, text=note.text + hint),
                                   row.until if status else None):
                del self._topic_seen[key]
                return True
            return False
        return False

    def _quiet(self, event):
        if event and event.alert_only and self.watch_preferences.quiet(event.key):
            return True
        return super()._quiet(event)

    def _may_invalidate(self, key):
        if key in self.state.monitor_keys and self.watch_preferences.quiet(key):
            return False
        return super()._may_invalidate(key)

    def monitor_settings(self):
        """List only static public rules. Private conditions need an exact target."""
        text = ""
        if self.monitor_rules:
            text = "当前监测条件为 " + "、".join(self.monitor_rules[:6]) + "。"
            if len(self.monitor_rules) > 6:
                text += f"另有 {len(self.monitor_rules)-6} 条公开条件，未在此列出。"
        if self.readings.has_private_rules(self):
            text += "受限条件请用“条件 M号”逐项核实。"
        if not text:
            return "本窗口没有开放可查看的监测条件。"
        return text + self.watch_preferences.describe(self) + "条件不代表当前读数。"

    def pending_question_change(self, job):
        if super().pending_question_change(job):
            return True
        if not self.review_pending or job.kind != "chat":
            return False
        e = job.events[0]
        now, pending = self.source.read_boundary()
        return any(type(p) is _WorkTurn and p.at <= now and p.seq > e.seq and p.key == e.key
                   for p in pending)

    def _receipt_detail(self, event, purpose):
        if self.status_sources and event is not None and (event.alert_only or purpose == "invalidate"):
            return checked_status(self, event, purpose, TopicAccess)
        return super()._receipt_detail(event, purpose)

    def _evidence(self, event, terms, push):
        """Resolve the hub's opaque handle and the exact delivered snapshot afresh."""
        if not terms or type(event) is not _Unresolved:
            return None
        box = self.source
        with box._lock:
            ref = box._origins.get(event.key)
        if not ref or not any(s == ref[0] for s, _ in terms):
            return None
        with box._state_lock:
            # waiting checks the current mapped revision, state, interval and read.
            if not self._permitted(event.key, event.seq, "waiting"):
                return None
            try:
                row = box._live(ref)
                if (row.participants is not None or box.person in row.completed_by
                        or row.requires or push and not box._permit(ref, row, "push")):
                    return None
                matches = frozenset((s, t) for s, t in terms if s == ref[0] and _contains(row.text, t))
                if matches:
                    return ref[0], row.version, row.text, matches
            except _Unavailable:
                return None

    def _outcome(self, ref, row, now):
        """A body-free correction may identify a settled state only with full grants."""
        if (ref[0] not in self._topic_outcomes or row.state not in ("done", "cancelled")
                or row.participants is not None or row.requires or now < row.start
                or row.until is not None and now >= row.until):
            return None
        box = self.source
        try:
            if box._live(ref) == row and all(box._permit(ref, row, p) for p in ("read", "push", "status")):
                return row.state
        except _Unavailable:
            pass
        return None

    def _write_topic(self, event, note, evidence=None):
        """No hub lock crosses the call to the receiver. Decline is not an I/O error."""
        plain = note
        purposes = set()
        if evidence:
            purposes.add("read")
            if note.kind == "push":
                purposes.add("push")
        if note.previous or not evidence:
            purposes.add("invalidate")
        box = self.source
        with box._lock:
            ref = box._origins.get(event.key)
        if not ref:
            return False
        with box._state_lock:
            current = box._committed.get(ref)
            if current is None:
                return False
            if "invalidate" in purposes and not self._permitted(event.key, event.seq, "invalidate"):
                return False
            if evidence and self._evidence(event, evidence[3], note.kind == "push") != evidence:
                return False
            if not evidence and note.status == "unavailable":
                outcome = self._outcome(ref, current, box.clock())
                if outcome is not None:
                    purposes.update(("read", "push", "status"))
                    state = "已完成" if outcome == "done" else "已取消"
                    note = replace(note, status=outcome,
                                   text=f"{note.reference} 已失效。来源确认该事项{state}，请勿再依据旧原文。")
        access = TopicAccess(box.person, *ref, current.version, frozenset(purposes))
        expiry = current.until if evidence or "status" in purposes else None
        if self._checked_topic(access, note, expiry):
            return True
        if "status" not in purposes:
            return False
        # The host may still allow retiring the old receipt. Do not retain
        # its lock or reuse the snapshot/grants from the richer attempt.
        with box._state_lock:
            try:
                if box._live(ref) != current or not self._permitted(event.key, event.seq, "invalidate"):
                    return False
            except _Unavailable:
                return False
        minimal = replace(access, purposes=frozenset({"invalidate"}))
        return self._checked_topic(minimal, plain, None)

    def _checked_topic(self, access, note, expiry):
        gate = self._topic_gate(access) if self._topic_gate is not None else nullcontext(True)
        with gate as ok:
            if ok is not True or (expiry is not None and self.source.clock() >= expiry):
                self.topic_declined += 1
                return False
            self._deliver(note)
            return True
        raise RuntimeError("写出核验不能吞掉收件错误。")

    def _send_topic(self, event, evidence, now, push, *, once=False):
        source, version, body, matches = evidence
        prior = self._topic_seen.get(event.key)
        if not prior or prior[0] != event.seq:
            number = self._topic_serial + 1
        else:
            number = prior[1]
        supersedes = ""
        if prior and prior[1] != number and self._permitted(event.key, event.seq, "invalidate"):
            supersedes = f"原 F{prior[1]} 已失效。"
        note = "只查一次，提醒设置未变。" if once else ""
        name = self.topic_names.display[source]
        line = (f"{note}{supersedes}F{number} · {name} · 经办人未核实。"
                f"原文 {dumps(body, ensure_ascii=False)}")
        replaced = f"F{prior[1]}" if supersedes else None
        note = TopicReceipt(now, "push" if push else "answer", "关注待核", line,
                            self.admitted, f"F{number}", "current", replaced)
        if not self._write_topic(event, note, evidence):
            return False
        self._topic_serial = max(number, self._topic_serial)
        self._topic_seen[event.key] = event.seq, number, matches
        return True

    def _show_topics(self, page):
        count = 0
        skip = 4 * (page - 1)
        rows = (e for e in self.state.latest.values() if type(e) is _Unresolved)
        for event in sorted(rows, key=lambda e: e.at, reverse=True):
            now, pending = self.source.read_boundary()
            self.state.expire(now)
            if not self._enabled() or any(
                    e.source == "control" or type(e) is _WorkTurn or type(e) is _TopicTurn and e.value not in ("show", "settings")
                    or e.source == "inbox" and e.key == event.key for e in pending):
                break
            evidence = self._evidence(event, self.topics, False)
            if evidence:
                if skip:
                    skip -= 1
                    continue
                if count >= 4:
                    self.emit(now, "notice", "关注查询", f"还有可查原件，可查看第 {page+1} 页。")
                    break
                if self._send_topic(event, evidence, now, False):
                    count += 1
        if not count:
            self.emit(self.source.clock(), "notice", "关注查询", "本次没有可核对的关注原文。")

    def flush(self, at):
        super().flush(at)
        # Let the normal dispatcher coalesce changes and pending owner decisions.
        for key in tuple(self._topic_queue):
            now, pending = self.source.read_boundary()
            if pending:
                break
            self.state.expire(now)
            terms = self._topic_queue.pop(key)
            event = self.state.latest["inbox", key]
            prior = self._topic_seen.get(key)
            if not self._enabled() or prior and prior[0] == event.seq:
                continue
            evidence = self._evidence(event, terms, True)
            if evidence:
                self._send_topic(event, evidence, now, True)
            elif prior:
                if terms and self._permitted(key, event.seq, "invalidate"):
                    ref = f"F{prior[1]}"
                    correction = TopicReceipt(now, "push", "关注更正",
                                              f"{ref} 已变化或无法核实。请勿再依据旧原文。",
                                              self.admitted, ref, "unavailable")
                    if not self._write_topic(event, correction):
                        continue
                self._topic_seen.pop(key, None)

    def _locate(self,reference,*,once=False):
        """Resolve a previously accepted receipt, only for the same live edition."""
        now,pending = self.source.read_boundary()
        self.state.expire(now)
        if not (self.state.allow_once if once else self._enabled()):
            return None
        for key,(seq,n,terms) in self._topic_seen.items():
            if reference != f"F{n}":
                continue
            item = self.state.latest.get(("inbox",key))
            if (not item or item.seq!=seq or any(
                    x.source=="control" or type(x) in (_TopicTurn,_WorkTurn)
                    or x.source=="inbox" and x.key==key for x in pending)):
                return None
            proof = self._evidence(item,terms.intersection(self.topics),False)
            if proof:
                with self.source._lock:
                    ref = self.source._origins.get(key)
                if ref and ref[0]==proof[0]:
                    return now,ref,proof,item
            return None
        return None

    def resolve_topic(self,reference):
        """For the trusted host on the consumer thread after acknowledgement.

        Returns (source, key, version) for a current readable receipt. This does
        not grant future access. Check again at the host before opening a record.
        """
        if type(reference) is not str or not re.fullmatch(r"F[1-9][0-9]{0,9}",reference):
            return None
        match = self._locate(reference)
        if match:
            _,ref,proof,_ = match
            return ref[0],ref[1],proof[1]
        return None

    def lookup_exact(self,term):
        """Only an exact subscription can extend a one-off query to unassigned mail.

        No automatic choice when the term might also denote an addressed item.
        The owner may instead select the session-local F reference explicitly.
        """
        state = self.state
        def refuse(message):
            self.emit(self.source.clock(),"notice","关注复查","未读取正文。"+message)
        if not state.allow_once:
            return refuse("当前未启用一次查阅。")
        terms = frozenset(pair for pair in self.topics if pair[1] == term)
        known = (state._current(n) for n in state._by_number)
        disputed = (body for variants in state._disputed.values() for body in variants)
        if (any(body and match_status(body,term) is not False for body in known)
                or any(match_status(body,term) is not False for body in disputed)):
            return refuse("可能同时涉及本人来信。请按可见的关注编号复查，或换更明确的关键词。")
        found = None
        for event in state.latest.values():
            if type(event) is not _Unresolved:
                continue
            if self._evidence(event,terms,False):
                if found is not None:
                    return refuse("有不止一封符合条件。请指定一封的关注编号，如 只查一次来信 F1。")
                found = event
        now,pending = self.source.read_boundary()
        if found is None or any(e.source in ("inbox","control","chat") for e in pending):
            return refuse("未找到唯一且稳定的关注原件。")
        proof = self._evidence(found,terms,False)
        if not proof:
            return refuse("原件已变化或无法核实。")
        if not self._send_topic(found,proof,now,False,once=True):
            refuse("原件已变化或无法核实。")

    def lookup_topic(self,number,*,once):
        ref = f"F{number}"
        match = self._locate(ref,once=once)
        if match:
            now,_,(source,version,body,_),_ = match
            intro = "只查一次，提醒设置未变。" if once else ""
            name = self.topic_names.display[source]
            text = f"{intro}{ref} · {name} · 经办人未核实。原文 {dumps(body,ensure_ascii=False)}"
            note = TopicReceipt(now, "answer", "关注复查", text, self.admitted, ref, "current")
            if self._write_topic(match[3], note, match[2]):
                return
        self.emit(self.source.clock(),"notice","关注复查",f"未读取正文。当前无法核实 {ref} 或没有本次许可。")
