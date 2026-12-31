"""Explicit local measurement reads on the authenticated FocusSession consumer."""
from dataclasses import dataclass
import re

from .hub import EventHub, _Unavailable
from .catalogue import choose, reply_options
from .reading_amend import Answered
from .mailboxes import _name
from .reading_intent import ReadingRequest, reading_hint


@dataclass(frozen=True)
class Reading:
    """One host-approved button. Only its number and public caption are displayed."""
    source: str
    key: str | None  # None requires one and only one key ever accepted from this source.
    caption: str


_PURPOSES = frozenset(("read", "status"))
_INDEX = re.compile(r"[Mm]?([1-9][0-9]*)")
_UNKNOWN = "当前读数无法核实。"


class Readings:
    """Bind once in a fixed order. Use show only on an explicit personal turn.

    All targets need a registered Watch and status_sources opt-in. The host
    gate must bind all purposes and exact revision through the write. Its
    local Feed callbacks must be safe to call while the host gate is held.
    """

    def __init__(self, box, targets=()):
        if not isinstance(box, EventHub) or type(targets) not in (tuple, list):
            raise TypeError("请按固定顺序绑定本窗口的测点")
        items = []
        for entry in targets:
            if type(entry) in (tuple, list) and len(entry) == 3:
                entry = Reading(*entry)
            if type(entry) is not Reading or _name(entry.source) not in box.watches:
                raise ValueError("只可查询已绑定的数值监测来源")
            if entry.key is not None:
                _name(entry.key)
            label = entry.caption
            if (type(label) is not str or not 1 <= len(label) <= 128 or not label.isprintable()
                    or label != label.strip() or _INDEX.fullmatch(label)):
                raise ValueError("请提供单行公开名称，避免与测点编号重名")
            items.append(entry)
        self._box = box
        self._items = tuple(items)
        self.captions = tuple(p.caption for p in items)
        self.watches = tuple(box.watches[p.source].caption for p in items)
        self.pending = None
        self.answered = None

    @staticmethod
    def is_reply(event, pending):
        """Check only the scope and the surface form, never an observation."""
        if pending is None:
            return False
        key, seq, _, _, offered, _ = pending
        return event.key == key and event.seq > seq and event.value.rstrip("。") in offered

    def select(self, app, event, pending):
        """A short reply keeps the requested fact, never a stored value or grant."""
        if pending is None:
            return None
        key, seq, at, epoch, allowed, purpose = pending
        if key != event.key or event.seq <= seq:
            return None
        choice = event.value.strip().rstrip("。")
        now = self._box.clock()
        app.state.expire(now)
        if at <= event.issued <= event.at <= now < at + 60_000 and epoch == app.state._read_epoch:
            if index := choose(choice, allowed):
                return ReadingRequest(index, purpose=purpose)
        if purpose == "condition" and _INDEX.fullmatch(choice):
            # Do not turn an expired or out-of-menu choice into a data read.
            return ReadingRequest(0, purpose=purpose)
        return None

    def display_target(self, ref):
        """A stable, explicit host binding. Never expose a raw key or infer a device."""
        matches = [f"M{i} {p.caption}" for i, p in enumerate(self._items, 1)
                   if p.key is not None and (p.source, p.key) == ref]
        return matches[0] if len(matches) == 1 else ""

    def related(self, text):
        return reading_hint(text, self.captions)

    def target(self, number):
        return self._items[number-1]

    def available(self, app, point):
        return (point.source in app.status_sources and
                app.state.monitor_allowed(device=point.source in self._box.device_watches))

    def _resolve(self, selector):
        if type(selector) is int:
            return (selector,)
        if type(selector) is not str:
            return ()
        if token := _INDEX.fullmatch(selector):
            return (int(token[1]),) if len(token[1]) <= 9 else ()
        return tuple(i for i, name in enumerate(self.captions, 1) if name == selector)

    def _reference(self, point):
        # Under the hub state lock. Never enumerate the producer's live table.
        if point.key is not None:
            return point.source, point.key
        matches = (ref for ref in self._box._committed if ref[0] == point.source)
        first = next(matches, None)
        return first if next(matches, None) is None else None

    def _unchanged(self, point, ref, row):
        # A writer can be waiting on the host gate. Never block behind that writer.
        box = self._box
        if not box._state_lock.acquire(blocking=False):
            return False
        try:
            return (ref == self._reference(point) and ref not in box._unavailable
                    and ref not in box._conflict and box._committed.get(ref) == row
                    and box._head.get(ref) == row)
        finally:
            box._state_lock.release()

    def clarify(self, app, text, *, suggested=False, purpose=None, request=None):
        """A catalogue hint or model suggestion carries no authority to read."""
        choices = reading_hint(text, self.captions)
        if not choices and not (self._items and suggested):
            return False
        if re.search(r"来信|邮件|通知里|原文|信件",text) or purpose == "mail":
            app.emit(app.source.clock(),"notice","请核对来源",
                     "要查信件还是测点？查原文请用 查来信 关键词，查最新值请用 查读数。未读取，未改设置。")
            return True
        if re.search(r"条件|门限|阈值|报警|告警|触发|提醒",text) or purpose == "condition":
            # Only the menu of public names is shown. A suggestion alone cannot
            # select a target or authorize a look-up.
            return self.show(app, None, choices=choices, purpose="condition", request=request)
        if purpose == "operation":
            app.emit(app.source.clock(), "notice", "未执行操作",
                     "这里不能控制设备。没有读取或修改。要核对最近上报可输入 查读数，改动设备请在来源端确认。")
            return True
        if purpose == "history":
            app.emit(app.source.clock(), "notice", "没有历史查询",
                     "只能核对最近上报，不能还原过去、比较趋势或预测。未读取，未改动。可输入 查读数 选择测点。")
            return True
        return self.show(app, None, choices=choices, explain=True)

    def show(self, app, selector="", *, choices=(), explain=False, request=None, purpose="current",
             named=False):
        """Consume the turn even on failure. A candidate list never authorizes a read."""
        box = self._box
        now, queued = box.read_boundary()
        if app.source is not box or any(e.source == "control" for e in queued):
            app.emit(now, "notice", "读数核对", _UNKNOWN)
            return True
        app.state.expire(now)
        ids = self._resolve(selector) if choices == () else ()
        if purpose not in ("current", "condition"):
            raise ValueError("指定本次要核实的内容。")
        condition = purpose == "condition"
        if condition and len(ids) == 1 and not 1 <= ids[0] <= len(self._items):
            app.emit(now, "notice", "监测条件", "请重新指定有效的测点编号。没有读取或修改。")
            return True
        if len(ids) == 1 and 1 <= ids[0] <= len(self._items):
            i = ids[0]
            point = self._items[i-1]
            epoch = app.state._read_epoch
            if condition and point.source in box.public_rules:
                if self.available(app, point):
                    self._condition(app, now, i, point)
                else:
                    app.emit(now, "notice", "监测条件", "本窗口无法核实这项条件。")
                    return True
            elif not self._write(app, i, point, condition=condition):
                if condition:
                    app.emit(box.clock(), "notice", "监测条件", "本窗口无法核实这项条件。未显示读数或修改设置。")
                else:
                    app.emit(box.clock(), "notice", "读数核对", _UNKNOWN)
                return True
            # A synchronous receiver must confirm the result. Do not remember
            # the grant, text, value or a turn already waiting behind this one.
            if request is not None:
                end = box.clock()
                app.state.expire(end)
                if epoch == app.state._read_epoch and app._next_turn_clear(request.key):
                    self.answered = Answered(request.key, request.seq, end, epoch, i, purpose)
            return True
        # Resolve duplicate captions against the complete registration first.
        # A revoked namesake cannot silently change the selected target.
        wanted = choices or ids or range(1, len(self._items) + 1)
        visible = [i for i, p in enumerate(self._items, 1) if i in wanted and self.available(app, p)]
        menu = [f"M{i} {self.captions[i-1]}" for i in visible]
        text = ("请按编号选择测点。" + "、".join(menu) + "。输入要查的 M 号。"
                if menu else "当前没有开放可查的测点。")
        if condition:
            text = ("要核对哪一项告警条件？" + "、".join(menu)
                    + "。请输入“条件 M号”。未读数或修改。"
                    if menu else "本窗口没有可查看的对应条件。")
        if explain:
            text = "没有读取或修改。这里只能核对最近上报，不能调设备、查历史或预测。" + text
        locations = (reply_options(self.captions, self.watches, choices, visible)
                     if request and named else {})
        if request and (locations or condition) and app._next_turn_clear(request.key):
            if locations:
                text += "也可在一分钟内，下一句直接回复位置名或项目名选择。"
                if "1" in locations:
                    text += "也可以直接回复编号数字。"
            if condition and named:
                locations.update({f"M{i}": i for i in visible})
        else:
            locations = {}
        epoch = app.state._read_epoch
        app.emit(now, "notice", "选择测点", text)
        if request and (locations or condition):
            end = box.clock()
            app.state.expire(end)
            if epoch == app.state._read_epoch and app._next_turn_clear(request.key):
                self.pending = (request.key, request.seq, end, epoch, locations, purpose)
        return True

    def has_private_rules(self, app):
        return any(p.source not in self._box.public_rules and self.available(app, p)
                   for p in self._items)

    def _condition(self, app, now, index, point):
        rule = self._box.watches[point.source]
        scope = ("这是设置，未读取当前值或修改条件。" if point.source in self._box.public_rules
                 else "已核对当前权限。未显示读数或修改条件。")
        text = f"M{index} · {point.caption}。告警条件为 {rule.describe()}。" + scope
        if app.watch_preferences.blocked((point.source, point.key)):
            text += "该测点提醒已暂停。"
        app.emit(now, "notice", "监测条件", text)

    def _write(self, app, index, point, *, condition=False):
        from .topics import TopicAccess
        box = self._box
        if app._topic_gate is None or not self.available(app, point):
            return False
        with box._state_lock:
            try:
                ref = self._reference(point)
                if ref is None or ref in box._unavailable:
                    return False
                handle = box._handles.get(ref)
                if ("inbox", handle) not in app.state.latest:
                    return False
                first = box._live(ref)
                if not all(box._permit(ref, first, p) for p in ("read", "status")):
                    return False
            except _Unavailable:
                return False
        access = TopicAccess(box.person, *ref, first.version, _PURPOSES)
        feed = box.feeds[point.source]
        writing = False
        try:
            with app._topic_gate(access) as ok:
                if ok is not True or not all(feed.permit(box.person, ref[1], first.version, p)
                                             is True for p in ("read", "status")):
                    return False
                row = feed.read(ref[1])
                if (row != first or not self._unchanged(point, ref, row)
                        or row.value is None or row.requires or row.state != "open"
                        or row.finished or box.person in row.completed_by
                        or row.participants is not None and box.person not in row.participants):
                    return False
                now, queued = box.read_boundary()
                if (now < row.start or row.until is not None and now >= row.until
                        or any(e.source == "control" or e.source == "inbox" and
                               e.key == handle for e in queued)):
                    return False
                app.state.expire(now)
                if not self.available(app, point):
                    return False
                writing = True
                if condition:
                    self._condition(app, now, index, point)
                else:
                    line = (f"最近上报 {row.value}。来源未声明有效期。" if row.until is None
                            else f"当前读数 {row.value}。")
                    status = "达到" if box.watches[point.source].active(row.value) else "未达到"
                    app.emit(now, "answer", "测点读数",
                             f"M{index} · {point.caption} · {line}该值{status}告警条件。")
                return True
        except Exception:
            if writing:
                raise
            return False
        if writing:
            raise RuntimeError("测点核验不能吞掉收件错误")
        return False
