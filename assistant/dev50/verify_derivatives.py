"""Read-only checks for the local release, after check_sources(), recordings() and mail().

    checks = run_path(str(HERE / "verify_derivatives.py"))
    audit = run_path(str(HERE / "envelope/desk.py"))["audit"]
    counts = checks["verify_derivatives"](HERE, PINNED, audit)
    checks["verify_keyboard_binding"](HERE, version=version, wheel_sha256=PIN,
                                      binding=keyboard_entry)

Use the verified installation version and wheel digest. keyboard_entry comes from
an independently pinned, capture-time manifest. It contains version, wheel_sha256,
mode ("installed") and files (kit-relative POSIX paths to SHA-256 hex digests).
No fallback to the current files or summary as a source of capture credentials.
"""

from hashlib import sha256
import json
from pathlib import Path
import re


def _need(ok, reason):
    if not ok:
        raise ValueError(reason)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        _need(key not in result, "回放记录含重复字段")
        result[key] = value
    return result


def _parse(data):
    return json.loads(data, object_pairs_hook=_unique)


def _canonical(value):
    # eventlab.replay.digest hashes canonical JSON, not observed.json file bytes.
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf8")


def _live_log(runs):
    rows = [_parse(line) for line in (runs / "interaction.jsonl").read_bytes().splitlines()]
    _need(rows and all(type(r) is list and len(r) == 3 for r in rows), "追加交互行格式")
    _need([v for _, k, v in rows if k == "退出码"] == [0]
          and rows[-1][1] == "退出码" and type(rows[-1][2]) is int, "追加交互未正常结束")
    appended = "".join(v for _, k, v in rows if k == "追加字节")
    _need(appended.encode("utf8") == (runs / "append.jsonl").read_bytes(), "追加原件字节不同")
    return [v for _, k, v in rows if k == "终端"]


def _check_text(runs, name, expected):
    folder = runs / name
    record = _parse((folder / "observed.json").read_bytes())
    _need(sha256(_canonical(record)).hexdigest() == expected, name + " 原生记录摘要不符")
    _need(record["allow_once"] is (name == "once-on"), name + " 单查权限不同")
    events = [_parse(line) for line in (folder / "events.jsonl").read_bytes().splitlines()]
    inbox = [{k: e[k] for k in ("key", "seq", "value")} for e in events if e["source"] == "inbox"]
    path = runs / "append.jsonl" if name == "live" else folder / "合成来信.jsonl"
    letters = [_parse(line) for line in path.read_bytes().splitlines()]
    _need(_canonical(letters) == _canonical(inbox), name + " 来信与受理顺序不同")

    lines = (_live_log(runs) if name == "live"
             else (folder / "终端.txt").read_text(encoding="utf8").splitlines())
    marker = "本机合成回放已核对，摘要"
    _need(len(lines) >= 2 and lines[-2] == marker + " " + expected
          and sum(s.lstrip().startswith(marker) for s in lines) == 1
          and lines[-1].startswith("收完 "), name + " 缺少唯一正确的末尾回放摘要")
    rows = [f'{r["at"]:6} ms  {r["label"]}  {r["text"]}' for r in record["terminal"]]
    written = [s for s in lines if re.match(r"^\s*\d+\s*ms\b", s)]
    _need(rows and written == rows and lines[-len(rows)-2:-2] == rows,
          name + " 终端收件的数量、时刻、次序或正文与原生写出不同")
    return len(rows)


def verify_derivatives(here, pinned, audit):
    """Use the native checks already performed by mail() and the trusted desk.audit."""
    runs = Path(here) / "runs"
    counts = {name: _check_text(runs, name, pinned[name])
              for name in ("live", "once-on", "once-off")}
    _, stamp, view = audit(runs / "desk", pinned["desk"])
    actual = _parse((runs / "派车收件.json").read_bytes())
    _need(stamp == pinned["desk"] and view and _canonical(view) == _canonical(actual),
          "派车应用实收与已核原生记录投影不同")
    counts["desk"] = len(view)
    return counts


def verify_keyboard_binding(here, *, version, wheel_sha256, binding):
    """Check capture provenance in addition to, never instead of, tests/read_keyboard.py."""
    _need(isinstance(binding, dict) and isinstance(version, str) and version
          and binding.get("version") == version and binding.get("mode") == "installed"
          and isinstance(wheel_sha256, str) and re.fullmatch(r"[0-9a-f]{64}", wheel_sha256)
          and binding.get("wheel_sha256") == wheel_sha256, "键盘采集版本、安装件或模式不符")
    files = binding.get("files")
    _need(isinstance(files, dict), "缺少独立的键盘采集文件摘要")
    data = {}
    for name in ("keyboard.json", "summary.json"):
        relative = "runs/keys/" + name
        raw = (Path(here) / relative).read_bytes()
        _need(files.get(relative) == sha256(raw).hexdigest(), relative + " 未绑定或摘要不符")
        data[name] = _parse(raw)
    log, summary = data["keyboard.json"], data["summary.json"]
    _need(log["mode"] == summary["mode"] == "installed" and summary["passed"] is True
          and type(log["exit_code"]) is int and log["exit_code"] == 0
          and summary["trace_sha256"] == files["runs/keys/keyboard.json"],
          "键盘采集模式、退出状态或汇总中的原件摘要不符")
    return True
