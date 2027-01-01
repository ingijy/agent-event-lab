"""Validate trusted synthetic shifts. The host must preflight 本人 with user_turn."""
import json
import re


_WIDTH = {"纸": 4, "图": 2, "信": 6, "群": 5, "校验": 3, "本人": 3}


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 字段不能重名")
    return obj


def _reject_number(_):
    raise ValueError("数值只接受 JSON 整数")


def _advance(last, key, number):
    previous = last.get(key, 0)
    if type(number) is not int or number <= previous or (previous == 0 and number != 1):
        raise ValueError("同一来源同一项的序号或版本须从 1 开始，随后严格增大")
    last[key] = number


def _events(rows):
    if type(rows) is not list or not 1 <= len(rows) <= 36:
        raise ValueError("events 须含 1 到 36 条事件")
    step = -1
    last = {}
    once = set()
    for pos, row in enumerate(rows, 1):
        try:
            if type(row) is not list or len(row) < 2:
                raise ValueError("事件须为含步号和来源的数组")
            at, kind = row[:2]
            if type(at) is not int or not step < at <= 35:
                raise ValueError("步号须为 0 到 35 的整数且严格增大")
            step = at
            if type(kind) is not str or _WIDTH.get(kind) != len(row):
                raise ValueError("来源或字段数量不符")
            if kind in ("图", "校验"):
                if kind in once:
                    raise ValueError("每场图和校验各限一次")
                once.add(kind)
            if kind == "校验" and type(row[2]) is not bool:
                raise ValueError("校验标志须为布尔值")
            if kind == "纸":
                _advance(last, (kind, ""), row[2])
                if row[2] > 2**63 - 1:
                    raise ValueError("纸张序号超出设备范围")
                if type(row[3]) is not int or not 0 <= row[3] <= 100:
                    raise ValueError("纸张余量须为 0 到 100 的整数")
            if kind in ("信", "群"):
                if type(row[2]) is not str or not re.fullmatch("[a-z]{1,24}", row[2]):
                    raise ValueError("件号和组号限 1 到 24 个小写英文字母")
                _advance(last, (kind, row[2]), row[3])
                if kind == "信" and type(row[4]) is not bool:
                    raise ValueError("直送标志须为布尔值")
            if kind in ("信", "群", "本人"):
                text = row[-1]
                if type(text) is not str or not text.strip() or len(text) > 500 or not text.isprintable():
                    raise ValueError("文字限 1 到 500 个可见字符，不能全为空格")
        except ValueError as error:
            raise ValueError(f"第 {pos} 条事件，{error}") from None


def parse(data: bytes) -> list[dict]:
    """Decode a complete UTF-8 JSONL script without executing or rewriting any row."""
    if type(data) is not bytes or not data:
        raise ValueError("请提供非空的 UTF-8 JSONL 字节")
    lines = data.removesuffix(b"\n").split(b"\n", 16)
    if len(lines) > 16:
        raise ValueError("每份剧本最多 16 场")
    scenes = []
    names = set()
    for line_no, raw in enumerate(lines, 1):
        try:
            if raw.startswith(b"\xef\xbb\xbf"):
                raise ValueError("请保存为 UTF-8 无 BOM")
            try:
                scene = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                                   parse_float=_reject_number, parse_constant=_reject_number)
            except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
                raise ValueError("每行须为有效的 UTF-8 JSON，不能留空行") from None
            if type(scene) is not dict or scene.keys() != {"id", "events"}:
                raise ValueError("每场只接受 id 和 events 两个字段")
            name = scene["id"]
            if type(name) is not str or not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_-]{0,19}", name):
                raise ValueError("id 限 1 到 20 个英文字母、数字、下划线或短横线，首字符须为字母或数字")
            if name in names:
                raise ValueError("场次 id 不能重复")
            names.add(name)
            _events(scene["events"])
            scenes.append(scene)
        except ValueError as error:
            raise ValueError(f"第 {line_no} 行，{error}") from None
    return scenes
