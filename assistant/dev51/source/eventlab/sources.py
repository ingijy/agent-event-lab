"""Read pinned UTF-8 JSONL feeds or an explicitly trusted local replay."""
import json
from pathlib import Path

from .domain import Event
from .model import _unique_fields


FILE_SOURCES = ("group", "inbox", "probe", "screen", "organizer")
MAX_EVENTS = 9000
# Even 2,000 supplementary characters escaped as surrogate pairs fit in 24 KiB.
MAX_LINE_BYTES = 32 * 1024


def _parse(raw, source, where, *, devices=False, processes=False):
    try:
        row = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        if raw.startswith(b"\xef\xbb\xbf"):
            raise ValueError(f"{where} 含字节序标记，请保存为 UTF-8 无 BOM") from None
        raise ValueError(f"{where} 需为 UTF-8 JSON，字段不能重复") from None
    if not isinstance(row, dict):
        raise ValueError(f"{where} 需要一个事件对象")
    if source is None:
        if "source" not in row:
            raise ValueError(f"{where} 必须明确声明 source")
    elif row.get("source", source) != source:
        raise ValueError(f"{where} 的来源与指定来源不符")
    else:
        row["source"] = source
    try:
        if processes and source is None and row["source"] == "process":
            from .processes import ProofEvent
            return ProofEvent(**row)
        if devices and source is None and row["source"] == "device":
            from .devices import DeviceEvent
            if type(row.get("submitted")) is not int:
                raise ValueError("缺少设备提交时刻")
            return DeviceEvent(**row)
        event = Event(**row)
        event.value.encode("utf-8")  # json.loads accepts escaped lone surrogates.
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{where} 的事件字段或取值无效") from None
    return event


def _lane(source, path, remaining, max_at_ms, *, devices=False, processes=False):
    label = "回放" if source is None else source
    if not isinstance(path, (str, Path)) or not str(path) or "\x00" in str(path):
        raise ValueError(f"{label} 文件路径无效")
    lane = []
    try:
        with Path(path).open("rb") as stream:
            while raw := stream.readline(MAX_LINE_BYTES + 1):
                where = f"{label} 第 {len(lane) + 1} 行"
                if len(lane) >= remaining:
                    raise ValueError(f"{where} 超出所有来源合计事件上限")
                if len(raw) > MAX_LINE_BYTES:
                    raise ValueError(f"{where} 超过每行 {MAX_LINE_BYTES} 字节上限")
                event = _parse(raw, source, where, devices=devices, processes=processes)
                if lane and event.at < lane[-1].at:
                    raise ValueError(f"{where} 的到达时间 at 不能早于上一行")
                if max_at_ms is not None and event.at > max_at_ms:
                    raise ValueError(f"{where} 超出 {max_at_ms} 毫秒的发送时限")
                lane.append(event)
    except (OSError, UnicodeError):
        raise ValueError(f"无法读取 {label} 来源文件") from None
    if not lane:
        raise ValueError(f"{label} 来源文件为空")
    return lane


def load_lanes(feeds, *, limit=MAX_EVENTS, max_at_ms=None) -> dict[str, list[Event]]:
    """Validate all (source, path) pairs before starting any producer.

    Each source occurs once. Arrival times in each file are non-decreasing
    milliseconds from a common origin. Optional max_at_ms bounds the last
    scheduled arrival, not receiver latency. Keep ties and retransmissions.
    """
    if type(limit) is not int or limit < 1:
        raise ValueError("事件总数上限必须是正整数")
    if max_at_ms is not None and (type(max_at_ms) is not int or max_at_ms < 0):
        raise ValueError("发送时限必须是非负整数毫秒")
    try:
        pairs = iter(feeds)
    except TypeError:
        raise ValueError("需要一组来源与文件路径") from None
    lanes = {}
    remaining = limit
    for pair in pairs:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise ValueError("每个来源需要一个名称和一个文件路径")
        source, path = pair
        if not isinstance(source, str) or source not in FILE_SOURCES:
            raise ValueError("可用文件来源为 " + "、".join(FILE_SOURCES))
        if source in lanes:
            raise ValueError(f"{source} 来源只能指定一次")
        lanes[source] = _lane(source, path, remaining, max_at_ms)
        remaining -= len(lanes[source])
    if not lanes:
        raise ValueError("至少需要一个文件来源")
    return lanes


def load_replay(path: str | Path) -> list[Event]:
    """Read a trusted local scenario, never an external feed.

    Calling this entry point explicitly trusts the file to supply chat and
    control events. Each record must name its source. Keep file order at ties,
    including retransmissions. This only parses the file, it does not run it.
    """
    if isinstance(path, (str, Path)) and str(path).replace("\\", "/").startswith("//"):
        raise ValueError("仅接受本机回放文件")
    return _lane(None, path, MAX_EVENTS, 60_000)
