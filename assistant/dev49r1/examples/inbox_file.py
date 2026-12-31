"""一个可信本地写者，只追加 UTF-8 JSON 行。调用者负责确认来源和收件人。"""
import json
import os
from pathlib import Path
import re
import stat

_MAX_BYTES = 1 << 20
_MAX_LINE = 32 << 10  # 不计 LF 或 CRLF
_MAX_ROWS = 512


def _local(path):
    try:
        raw = os.fspath(path)
    except TypeError:
        raise ValueError("请指定本机普通文件") from None
    if (not isinstance(raw, str) or not raw or raw.endswith(("/", "\\"))
            or raw.replace("\\", "/").startswith("//")):
        raise ValueError("请指定本机普通文件")
    file = Path(raw)
    if os.name == "nt":
        from ctypes import windll
        if file.drive and not file.is_absolute():
            raise ValueError("请使用完整盘符路径或相对路径")
        for part in file.parts:
            if part in (file.anchor, ".."):
                continue
            reserved = os.path.isreserved(part) if hasattr(os.path, "isreserved") else Path(part).is_reserved()
            if reserved or ":" in part or part.endswith((" ", ".")):
                raise ValueError("不能读取设备或备用数据流")
        file = file.absolute()
        if (not re.fullmatch("[a-zA-Z]:", file.drive)
                or windll.kernel32.GetDriveTypeW(file.anchor) not in (3, 6)):
            raise ValueError("仅支持本机固定磁盘或内存盘")
    return file.absolute()


def _snapshot(file, identity=None):
    # 不把链接、重解析点或替换后的同名文件当作新信源。
    for part in (*reversed(file.parents), file):
        info = part.lstat()
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("来源路径不能经过链接或重解析点")
    if not stat.S_ISREG(info.st_mode) or not info.st_ino:
        raise ValueError("需要可识别的普通文件")
    if identity is not None and not os.path.samestat(identity, info):
        raise ValueError("来源文件已被替换")
    with file.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("来源文件已被替换")
        data = stream.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError("来源文件超过 1 MiB")
    if data.startswith(b"\xef\xbb\xbf"):
        raise ValueError("请用无 BOM 的 UTF-8")
    return info, data


def _fields(pairs):
    obj = dict(pairs)
    if len(pairs) != 3 or obj.keys() != {"key", "seq", "value"}:
        raise ValueError
    return obj


def _row(line, number):
    try:
        if b"\r" in line or len(line) > _MAX_LINE:
            raise ValueError
        obj = json.loads(line.decode("utf-8"), object_pairs_hook=_fields)
        if not isinstance(obj, dict):
            raise ValueError
        key, seq, value = obj["key"], obj["seq"], obj["value"]
        if (not isinstance(key, str) or not re.fullmatch("[a-z0-9_-]{1,64}", key)
                or key in {"gate", "case", "digest"}
                or type(seq) is not int or seq < 1
                or not isinstance(value, str) or not value.strip()
                or len(value) > 2000 or not value.isprintable()):
            raise ValueError
        return key, seq, value
    except (ValueError, RecursionError):
        raise ValueError(f"第 {number} 行无效，请核对 UTF-8、长度及 key、seq、value") from None


class InboxFile:
    """每次返回新增的完整行。遇错请停止本轮。只支持可信本地目录和单个追加写者。"""
    def __init__(self, path):
        self._file = _local(path)
        self._identity, self._seen = _snapshot(self._file)
        self._offset = self._count = 0

    def poll(self):
        return self._take(False)

    def finish(self):
        return self._take(True)

    def _take(self, final):
        _, data = _snapshot(self._file, self._identity)
        if not data.startswith(self._seen):
            raise ValueError("文件被截断或原有内容已改变")
        *lines, tail = data[self._offset:].split(b"\n", _MAX_ROWS + 1)
        if self._count + len(lines) + bool(tail) > _MAX_ROWS:
            raise ValueError("来信文件最多 512 行")
        if len(tail.removesuffix(b"\r")) > _MAX_LINE:
            raise ValueError("单行超过 32 KiB")
        if final and tail:
            raise ValueError("末行不完整，请以 LF 或 CRLF 结束")
        batch = [_row(line.removesuffix(b"\r"), n)
                 for n, line in enumerate(lines, self._count + 1)]
        self._offset = len(data) - len(tail)
        self._count += len(batch)
        self._seen = data
        return batch
