"""Explicit local measurement reads on the authenticated FocusSession consumer."""
from dataclasses import dataclass
import re

from .hub import EventHub, _Unavailable
from .mailboxes import _name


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

    def select(self, app, event, pending):
        """Only the next explicit location in a single-quantity local menu."""
        if pending is None:
            return None
        key, seq, at, epoch, allowed = pending
        now = self._box.clock()
        app.state.expire(now)
        if (key == event.key and event.seq > seq and 0 <= event.at-at
                and 0 <= now-at < 60_000 and epoch == app.state._read_epoch):
            return allowed.get(event.value.strip().rstrip("。"))

    def _locations(self, choices, visible):
        # Resolve registered names against the entire proposed set. A hidden
        # or ambiguous row must never turn a location into a unique match.
        if len(choices) < 2 or set(choices) != set(visible):
            return {}
        locations, measures = {}, set()
        for i in choices:
            site, sep, name = self.captions[i-1].rpartition("·")
            site = site.strip()
            if (not sep or not name.strip() or not 2 <= len(site) <= 32 or site in locations
                    or not re.fullmatch(r"[\w-]+", site)):
                return {}
            measures.add(name.strip())
            locations[site] = i
        return locations if len(measures) == 1 else {}

    def display_target(self, ref):
        """A stable, explicit host binding. Never expose a raw key or infer a device."""
        matches = [f"M{i} {p.caption}" for i, p in enumerate(self._items, 1)
                   if p.key is not None and (p.source, p.key) == ref]
        return matches[0] if len(matches) == 1 else ""

    def _allowed(self, app, point):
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

    def clarify(self, app, text, *, suggested=False, purpose=None):
        """A catalogue hint or model suggestion carries no authority to read."""
        from .reading_intent import reading_hint
        choices = reading_hint(text, self.captions)
        if not choices and not (self._items and suggested):
            return False
        if re.search(r"来信|邮件|通知里|原文|信件",text) or purpose == "mail":
            app.emit(app.source.clock(),"notice","请核对来源",
                     "要查信件还是测点？查原文请用 查来信 关键词，查最新值请用 查读数。未读取，未改设置。")
            return True
        if re.search(r"条件|门限|阈值|报警|告警|触发|提醒",text) or purpose == "condition":
            app.emit(app.source.clock(),"notice","监测条件",
                     app.monitor_settings() + "未执行操作。调节设备或改阈值请在来源端进行。")
            return True
        if purpose == "operation":
            app.emit(app.source.clock(), "notice", "未执行操作",
                     "这里不能控制设备。没有读取或修改。要核对最近上报可输入 查读数，改动设备请在来源端确认。")
            return True
        if purpose == "history":
            app.emit(app.source.clock(), "notice", "没有历史查询",
                     "只能核对最近上报，不能还原过去、比较趋势或预测。未读取，未改动。可输入 查读数 选择测点。")
            return True
        return self.show(app, None, choices=choices, explain=True)

    def show(self, app, selector="", *, choices=(), explain=False, request=None):
        """Consume the turn even on failure. A candidate list never authorizes a read."""
        box = self._box
        now, queued = box.read_boundary()
        if app.source is not box or any(e.source == "control" for e in queued):
            app.emit(now, "notice", "读数核对", _UNKNOWN)
            return True
        app.state.expire(now)
        ids = self._resolve(selector) if choices == () else ()
        if len(ids) == 1 and 1 <= ids[0] <= len(self._items):
            i = ids[0]
            point = self._items[i-1]
            if not self._write(app, i, point):
                app.emit(box.clock(), "notice", "读数核对", _UNKNOWN)
            return True
        # Resolve duplicate captions against the complete registration first.
        # A revoked namesake cannot silently change the selected target.
        wanted = choices or ids or range(1, len(self._items) + 1)
        visible = [i for i, p in enumerate(self._items, 1) if i in wanted and self._allowed(app, p)]
        menu = [f"M{i} {self.captions[i-1]}" for i in visible]
        text = ("请按编号选择测点。" + "、".join(menu) + "。输入要查的 M 号。"
                if menu else "当前没有开放可查的测点。")
        if explain:
            text = "没有读取或修改。这里只能核对最近上报，不能调设备、查历史或预测。" + text
        locations = self._locations(choices, visible) if request else {}
        if locations and app._next_turn_clear(request.key):
            text += "也可在一分钟内，下一句直接回复位置名查看。"
            self.pending = (request.key, request.seq, now, app.state._read_epoch, locations)
        app.emit(now, "notice", "选择测点", text)
        return True

    def _write(self, app, index, point):
        from .topics import TopicAccess
        box = self._box
        if app._topic_gate is None or not self._allowed(app, point):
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
                if not self._allowed(app, point):
                    return False
                line = (f"最近上报 {row.value}。来源未声明有效期。" if row.until is None
                        else f"当前读数 {row.value}。")
                status = "达到" if box.watches[point.source].active(row.value) else "未达到"
                writing = True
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
