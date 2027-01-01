"""One optional, owner-defined opportunity before a protected low alarm.

The host owns the intervals and the source. This state never grants a read,
rewrites a MeterSpec or acknowledges the original low condition.
"""
from collections.abc import Mapping
from threading import Lock

from .level_intent import Resolution


def check_row(alias, operation, limit, reading):
    return [alias, operation, limit, reading.generation if reading else None,
            reading.seq if reading else None]


class WarningScope:
    """Host-supplied continuity of set/show authority, independently per point.

    A producer may not know the target yet. Stamp the entire offer once, then
    compare to the last change for its eventual target. Nothing per user or
    per turn is retained outside an explicit replay capture.
    """
    def __init__(self, capture):
        self.lock = Lock()
        self._epoch = 0
        self._rights = {}
        self.record = [] if capture else None
        self.playback = {}

    def stamp(self):
        with self.lock:
            return self._epoch

    def change(self, key, enabled):
        with self.lock:
            if self._rights.get(key, (0, True))[1] != enabled:
                self._epoch += 1
                self._rights[key] = self._epoch, enabled

    def accepts(self, position, key, posted, origin, withdrawing):
        # Called under lock together with the synchronous commit. For replay,
        # use the external observations only. Recompute the decision here.
        version, enabled = self.playback.get(position, self._rights.get(key, (0, True)))
        if self.record is not None and (posted or version):
            self.record.append([position, key, posted, version, enabled])
        return (enabled or withdrawing) and min(origin, posted) >= version


class Warnings:
    def __init__(self, specs, ranges, gate, capture):
        if ranges is None:
            ranges = {}
        if not isinstance(ranges, Mapping) or gate is not None and (not callable(gate) or not ranges):
            raise ValueError("须由宿主登记个人预警范围和可选核验函数")
        self.specs = specs
        self.ranges = {}
        for name, bounds in ranges.items():
            if (type(name) is not str or name not in specs or type(bounds) not in (list, tuple)
                    or len(bounds) != 2 or any(type(b) is not int for b in bounds)
                    or not specs[name].low < bounds[0] <= bounds[1] <= specs[name].maximum):
                raise ValueError("个人预警范围必须高于原低值线，不能超过设备量程")
            self.ranges[name] = tuple(bounds)
        self.gate = gate
        self.checks = [] if capture and gate is not None else None
        self.limits = {}
        self.revisions = {}
        self.pending = {}
        self.latched = set()

    def permitted(self, key, operation, limit, reading=None):
        if self.gate is None:
            return True
        try:
            ok = self.gate(key, operation, limit, reading) is True
        except Exception:
            ok = False
        if self.checks is not None:
            self.checks.append([*check_row(key, operation, limit, reading), ok])
        return ok

    def reset(self, key):
        self.pending.pop(key, None)
        self.latched.discard(key)

    def apply(self, decision: Resolution, allowed):
        request = decision.proposal
        if request is None:
            return decision.issue
        key = request.alias
        refused = "设置未变。请核对预警权限、允许范围和单位。"
        if key not in self.ranges:
            return refused
        spec = self.specs[key]
        if request.action == "clear":
            # Withdrawal is local. It must remain possible after a revoked
            # read or push grant, without disclosing the former setting.
            self.revisions[key] = self.revisions.get(key, 0) + 1
            self.limits.pop(key, None)
            self.reset(key)
            return f"已撤销{spec.name}的个人预警，原告警规则不变。"
        if request.action == "set":
            limit = request.limit
            lo, hi = self.ranges[key]
            if not lo <= limit <= hi:
                return ("设置未变。个人预警必须高于原告警线，且在宿主允许的范围内。"
                        "严格低于某个整数时，实际提醒线会减一。")
            if not self.permitted(key, "set", limit):
                return refused
            # An accepted re-assertion may be a new principal's intent.
            self.revisions[key] = self.revisions.get(key, 0) + 1
            if self.limits.get(key) != limit:
                self.limits[key] = limit
                self.reset(key)
        else:
            limit = self.limits.get(key)
            if not self.permitted(key, "show", limit):
                return refused
        field = "读数" if spec.field.isascii() else spec.field
        label = "未设置" if limit is None else f"{field}不超过 {limit} {spec.unit}时提醒"
        scope = "" if allowed(key) else "当前提醒范围仍有限制，未开启推送。"
        return f"{spec.name}的个人预警为「{label}」。只看后续新样本，原告警规则不变。" + scope

    def observe(self, event, status, allowed, delay):
        key = event.key
        if key not in self.limits:
            return
        if status in ("open", "close"):
            self.reset(key)
        elif status == "conflict":
            self.pending.pop(key, None)
        elif status == "accepted":
            spec = self.specs[key]
            if event.value > self.limits[key]:
                self.reset(key)
            elif event.value <= spec.low or not allowed(key):
                self.cover(key)
            elif key not in self.latched:
                # A burst cannot reset the first deadline. Use the latest
                # valid value at delivery, never a retained sample body.
                until = event.sample_ms + spec.ttl_ms - 1
                self.pending.setdefault(key, min(event.at + delay, until))

    def cover(self, key):
        self.pending.pop(key, None)
        if key in self.limits:
            self.latched.add(key)

    def restrict(self, allowed):
        for key in tuple(self.pending):
            if not allowed(key):
                self.cover(key)
