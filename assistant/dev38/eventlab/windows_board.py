"""Run Windows OCR on the single packaged board. No screen capture or cached fallback."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from .domain import Event
from .feeds import BOARD_SHA, parse_board
from .model import _unique_fields


PACKAGE = Path(__file__).resolve().parent
SCRIPT = PACKAGE / "board_ocr.ps1"
FIXTURE = PACKAGE / "samples" / "board.png"
TIMEOUT = 20


def read_board() -> Event:
    """The board existed at time zero. LiveInbox stamps arrival after recognition."""
    if sys.platform != "win32":
        raise RuntimeError("本机文字识别仅支持 Windows")
    if not SCRIPT.is_file() or SCRIPT.resolve() != SCRIPT:
        raise RuntimeError("缺少包内文字识别脚本 board_ocr.ps1")
    try:
        if FIXTURE.resolve(strict=True) != FIXTURE or hashlib.sha256(FIXTURE.read_bytes()).hexdigest() != BOARD_SHA:
            raise RuntimeError("包内 board.png 路径或摘要不符")
    except OSError:
        raise RuntimeError("无法读取包内 board.png") from None

    shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-File", str(SCRIPT)],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Windows 文字识别超时（{TIMEOUT} 秒）") from None
    except OSError:
        raise RuntimeError("无法启动 Windows PowerShell 进行文字识别") from None
    if result.returncode:
        reason = {3: "缺少可用的 zh-Hans-CN 文字识别组件", 4: "board.png 路径或摘要不符"}
        detail = reason.get(result.returncode, "Windows 文字识别脚本未成功执行")
        raise RuntimeError(f"{detail}（退出码 {result.returncode}）")
    try:
        record = json.loads(result.stdout.decode("utf-8-sig"), object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        raise RuntimeError("Windows 文字识别未返回有效的单条记录") from None
    if not isinstance(record, dict) or record.get("sha256") != BOARD_SHA:
        raise RuntimeError("文字识别回执的图片摘要不符")
    if record.get("language") != "zh-Hans-CN" or not isinstance(record.get("text"), str):
        raise RuntimeError("文字识别回执缺少预期的语言或文字")
    try:
        return parse_board(record["text"], spaced=True, captured=0, available=0)
    except ValueError:
        raise RuntimeError("文字识别未读出完整的公告地点和版本") from None
