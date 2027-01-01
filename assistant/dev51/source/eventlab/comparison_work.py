"""Configure once at the authenticated keyboard. Recheck each business version."""
from dataclasses import dataclass
import json

from .conditions import Columns, OPS, _Subscription, _parts
from .model import Reply, _unique_fields
from .owner import _WorkTurn
from .topics import _TopicWork
from .work import WorkIntent

COMMANDS = ("对照", "采用对照", "停用对照", "查看对照")
_TTL = 60_000


@dataclass(frozen=True, kw_only=True)
class _Proposal(WorkIntent):
    name: str
    fields: Columns
    before: _Subscription
    request: str
    epoch: int

    def _forms(self):
        a, b = self.fields.first, self.fields.second
        options = {"SKIP": None}
        for op, (_, _, reverse) in OPS.items():
            options[f"{a} {op} {b}"] = op
            options[f"{b} {op} {a}"] = reverse
        return options

    def messages(self):
        f = self.fields
        prompt = ("Write the user's alert condition as a comparison of two integer columns. "
                  "The user writes in Chinese. Use exact column names. "
                  "Use SKIP if unclear, not asking to set their own alert, or any extra restriction. "
                  "Match the request exactly including what happens for equal values. "
                  "Return JSON. Use <, <=, ==, !=, >= or >.")
        schema = f"Table {f.title}, columns {f.first} and {f.second} in {f.unit}.\n"
        return [{"role": "system", "content": prompt},
                {"role": "user", "content": schema + "Request: " + self.request}]

    def response_schema(self):
        field = {"type": "string", "enum": list(self._forms())}
        return {"type": "object", "properties": {"condition": field},
                "required": ["condition"], "additionalProperties": False}

    def decision(self, reply):
        if (not isinstance(reply, Reply) or reply.finish_reason != "stop"
                or type(reply.text) is not str or len(reply.text) > 768):
            return False, None
        try:
            obj = json.loads(reply.text, object_pairs_hook=_unique_fields)
            if type(obj) is dict and set(obj) == {"condition"}:
                return True, self._forms()[obj["condition"]]
        except (KeyError, TypeError, ValueError, RecursionError):
            pass
        return False, None


@dataclass(frozen=True)
class _Menu:
    key: str
    request: int
    name: str
    before: _Subscription
    shown: int
    expires: int
    epoch: int


def _effect(pair, op):
    equality = "相等也响" if OPS[op][1](1, 1) else "相等不响"
    return f"{pair.expression(op)}，{equality}"


def _ready(app, event, name, before, epoch):
    """A newer turn must not approve an unseen or obsolete proposal."""
    now, pending = app.source.read_boundary()
    # One complete millisecond must remain for a strictly later answer.
    return (0 <= now - event.issued < _TTL - 1 and app.state._read_epoch == epoch
            and app.source._preference(name) == before and before.enabled
            and not any(e.source in ("chat", "control") for e in pending)
            and app.source._work_handoff(event.key, event.seq))


class ComparisonWork(_TopicWork):
    _menu = None

    def changed(self, app, event):
        menu, self._menu = self._menu, None
        if (not app.source.comparisons or type(event) is not _WorkTurn
                or event.value.partition(" ")[0] not in COMMANDS):
            return super().changed(app, event)
        # Exactly one consumer owns both the setting and any outstanding turn.
        self._retire(app, event)
        self._offered = self._suggestion = self._selection = None
        app.readings.answered = app.readings.pending = None
        result = self._command(app, event, menu)
        return result if isinstance(result, WorkIntent) else True

    def _command(self, app, event, menu):
        action, name, request = _parts(event.value)
        hub = app.source
        if action == "采用对照":
            now = hub.clock()
            if (menu and menu.key == event.key and menu.request + 1 == event.seq
                    and name == str(menu.request) and request in OPS
                    and menu.shown < event.issued <= event.at <= now < menu.expires
                    and menu.epoch == app.state._read_epoch):
                return self._apply_comparison(app, event, menu.name, menu.before, request)
            return self._expired(app, event)
        before = hub._preference(name)
        if before is None or not before.enabled or (action != "对照" and request):
            app.emit(event.at, "notice", "请选对照来源", "未改设置。可用“对照 来源代号”查看能比较的两列。")
            return
        if event.authority != before.authority:
            return self._expired(app, event)
        pair = hub.comparisons[name]
        if action == "查看对照":
            current = _effect(pair, before.symbol) if before.symbol else "未启用"
            app.emit(event.at, "answer", "当前对照", f"{pair.title}（{name}）{current}。")
            return
        if action == "停用对照":
            return self._apply_comparison(app, event, name, before, None)
        symbol = pair.exact(request)
        if symbol is not None:
            return self._apply_comparison(app, event, name, before, symbol)
        if len(request) > 240 or not 0 <= hub.clock() - event.issued < _TTL:
            return self._expired(app, event)
        epoch = app.state._read_epoch
        if request and self.suggest and not app._zero_chat and len(app._serving) < app.slots:
            job = _Proposal("chat", event.at, (event,), name=name, fields=pair,
                            before=before, request=request, epoch=epoch)
            self.current = (event.key, event.seq, None, epoch)
            return job
        reason = "请选择条件。"
        if request:
            reason = "未使用模型，请直接选择。"
        return self._present_comparison(app, event, name, before, epoch, reason)

    @staticmethod
    def _expired(app, event):
        app.emit(app.source.clock(), "notice", "对照未变",
                 "操作无效或已过期。请重新输入“对照 来源代号”核对条件。")

    def _apply_comparison(self, app, event, name, before, symbol):
        now = app.source.clock()
        if (not 0 <= now - event.issued < _TTL
                or not app.source._subscribe(name, before, symbol)):
            return self._expired(app, event)
        pair = app.source.comparisons[name]
        if symbol is None:
            effect = "已停用本来源对照。已发送的内容仍请按来源核实。"
        else:
            effect = (f"{_effect(pair, symbol)}。仅看本会话后续新版本中仍由你处理的记录，"
                      f"按当前授权和提醒范围送达。可输入 停用对照 {name}。")
        app.emit(now, "control", "对照设置", f"{pair.title}（{name}）{effect}")

    def _present_comparison(self, app, event, name, before, epoch, reason):
        if not _ready(app, event, name, before, epoch):
            return self._expired(app, event)
        pair = app.source.comparisons[name]
        choices = tuple(f"采用对照 {event.seq} {s}" for s in OPS)
        line = (f"{pair.title}（{name}）比较「{pair.first}」和「{pair.second}」，单位为{pair.unit}。"
                f"{reason}还未更改。依次为小于、小于等于、等于、不等于、大于等于、大于。"
                "仅限本次会话后续新版本。请从提问起一分钟内在本窗口下一句选定一个，或忽略。")
        app.offer_work(app.source.clock(), event.seq, line, choices, label="核对提醒条件")
        # Only completion of the synchronous visible write permits approval.
        # Do not hold any queue or source lock during the receiver callback.
        if _ready(app, event, name, before, epoch):
            self._menu = _Menu(event.key, event.seq, name, before, app.source.clock(),
                               event.issued + _TTL, epoch)

    def options(self, app, event, at, reason):
        if (app.source.comparisons and type(event) is _WorkTurn
                and event.value.partition(" ")[0] == "对照"):
            return app.emit(at, "notice", "对照未变", reason + "请用“对照 来源代号”直接选择条件。")
        return super().options(app, event, at, reason)

    def finish(self, app, job, end, reply):
        if not isinstance(job, _Proposal):
            return super().finish(app, job, end, reply)
        event = job.events[0]
        call = app.out["calls"][-1]
        if not self.current or self.current[:2] != (event.key, event.seq):
            call["superseded"] = True
            return
        self.current = None
        app.state.expire(end)
        if not _ready(app, event, job.name, job.before, job.epoch):
            call["superseded"] = True
            return self._expired(app, event)
        valid, op = job.decision(reply)
        if not valid:
            call["invalid_intent"] = True
            if app.on_chat_limit == "report":
                app.unanswered += 1
            else:
                app.out["invalid"] += 1
        if not op:
            app.emit(end, "notice", "对照未变", "无法确定完整条件。可用“对照 来源代号”直接选择，"
                     "或输入两列名称与比较符号。")
            return
        reason = f"请核实草案，{_effect(job.fields, op)}。若准确，输入 采用对照 {event.seq} {op}。"
        return self._present_comparison(app, event, job.name, job.before, job.epoch, reason)
