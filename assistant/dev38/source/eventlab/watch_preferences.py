"""Forward-only notification preferences for host-bound measurements.

These choices may remove an opportunity to interrupt. They never grant a
read, change a source subscription or turn off a global pause.
"""
import re

from .reading_intent import _parts

_TOGGLE = re.compile(r"(?:请)?(暂停|恢复|关闭|开启) *(.+?) *的?提醒")
_ALL = {"关闭设备关注": True, "恢复设备关注": False}
_ID = re.compile(r"M([1-9][0-9]{0,8})")


class WatchPreferences:
    def __init__(self, box):
        self.box = box
        self.devices_off = False
        self.muted = set()

    def blocked(self, ref):
        return ref in self.muted or (self.devices_off and ref[0] in self.box.device_watches)

    def quiet(self, key):
        if not self.muted and not self.devices_off:
            return False
        with self.box._lock:
            ref = self.box._origins.get(key)
        return ref is not None and self.blocked(ref)

    def _choose(self, text, readings):
        if match := _ID.fullmatch(text):
            return int(match[1])
        # Global uniqueness first. A hidden namesake, a shared suffix, or a
        # change in grants must never redirect an explicit setting.
        target, unit = _parts(text)
        matches = []
        for i, caption in enumerate(readings.captions, 1):
            name, measure = _parts(caption)
            if target == name and (not unit or unit == measure):
                matches.append(i)
        return matches[0] if len(matches) == 1 else None

    def describe(self, app):
        text = "设备组提醒已关闭。" if self.devices_off else ""
        names = []
        for i, caption in enumerate(app.readings.captions, 1):
            point = app.readings.target(i)
            if (point.source, point.key) in self.muted and point.source in app.status_sources:
                names.append(f"M{i} {caption}")
        if names:
            text += "单独暂停了" + "、".join(names[:6]) + ("等测点。" if len(names)>6 else "。")
        return text

    @staticmethod
    def is_control(line):
        return line in _ALL or _TOGGLE.fullmatch(line) is not None

    def apply(self, app, text):
        line = text.strip().rstrip("。")
        if line in _ALL:
            if not self.box.device_watches:
                return "未绑定设备类测点，设置未变。"
            self.devices_off = _ALL[line]
            message = "设备提醒已关闭。" if self.devices_off else "设备组已开启。单独暂停的测点仍然静音。"
            if not app.state.monitor_allowed(device=True):
                message += "总设置仍限制设备提醒。"
        elif change := _TOGGLE.fullmatch(line):
            requested = change[2].strip()
            n = self._choose(requested, app.readings)
            if not n or n > len(app.readings.captions):
                if not _ID.fullmatch(requested) and not app.readings.related(requested):
                    return None
                return "请指定唯一测点，设置未变。用“查读数”查看编号，例如“暂停 M1 提醒”。"
            point = app.readings.target(n)
            if point.key is None or not app.readings.available(app, point):
                return "该测点目前不能单独设置，范围未变。"
            ref = point.source, point.key
            if change[1] in ("暂停", "关闭"):
                self.muted.add(ref)
                message = f"已暂停 M{n} {point.caption} 的提醒。可输入“恢复 M{n} 提醒”。"
            else:
                self.muted.discard(ref)
                message = f"已解除 M{n} {point.caption} 的单独静音。"
                if self.blocked(ref):
                    message += "设备组仍然关闭。"
        else:
            return None
        # Retire old opportunities when closing, including a queued correction.
        app.discard_queued(lambda e: e.alert_only and self.quiet(e.key))
        app.state.changes.mute(lambda key: not self.quiet(key))
        for key in list(app._undelivered):
            if self.quiet(key):
                app._undelivered.pop(key)
        return message + "不补发旧提醒，查询权限未变。"
