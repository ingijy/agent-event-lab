"""Offline, read-only reproduction of the three public experiments."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from lab import orders, visit_replay


def check(ok, what):
    if not ok:
        raise ValueError(what)


def verify(root):
    """Read only ordinary files from the three published fixture directories."""
    wanted = {}
    for line in (root / "SHA256SUMS").read_text("utf8").splitlines():
        sha, name = line.split("  ", 1)
        check(name not in wanted, "duplicate checksum")
        wanted[name] = sha
    files = {}
    for section in ("demo", "evidence", "controls"):
        for path in (root / section).rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts:
                check(not path.is_symlink() and path.resolve().is_relative_to(root), "unexpected link")
                files[path.relative_to(root).as_posix()] = path
    check(files and files.keys() == wanted.keys(), "files differ from SHA256SUMS")
    for name, path in files.items():
        check(sha256(path.read_bytes()).hexdigest() == wanted[name], "checksum mismatch " + name)
    return len(files)


def validate_orders(rows):
    # Reference values test the calculation. They do not enter the scoring function.
    keys = "calls tokens required on_time missing late extra orders exact streams_at_80".split()
    expected = {
        "B0": (396, 38166, 50,  4, 6, 40, 30, 72, 40, 0),
        "B1": (168, 20553, 50, 21, 2, 27, 41, 72, 36, 0),
        "V":  (72,  10407, 50, 48, 2,  0, 41, 72, 36, 0),
        "L":  (36,   2232, 50, 50, 0,  0, 67, 72, 20, 12),
        "H":  (69,   9737, 50, 50, 0,  0, 22, 72, 52, 1),
        "R":  (69,   7456, 50, 50, 0,  0, 21, 72, 51, 3),
    }
    check(rows.keys() == expected.keys(), "methods")
    for arm, target in expected.items():
        check(tuple(rows[arm][k] for k in keys) == target, "order results changed " + arm)


def score(*args):
    cmd = [sys.executable, "-I", "-B", "-S", "-X", "utf8", "score.py", *args]
    run = subprocess.run(cmd, cwd=ROOT / "controls", stdout=subprocess.PIPE, check=True, timeout=60)
    return run.stdout.decode("utf8")


def settings():
    score("--self-test")
    m = json.loads(score("machine", "examples/machine-8B.jsonl", "--summary"))
    local = json.loads(score("controls", "examples/controls-local.jsonl", "--summary"))
    check(m["provided"] == m["required"] == 96 and m["recall"] == [36, 39]
          and m["false_alert"] == [48, 48] and m["kept_unknown"] == [0, 9]
          and m["pairs_both"]["change"] == [0, 25], "model decisions")
    check(local["strict_set"] == 10 and local["set_denominator"] == 30
          and local["wrong_grant"] == 1 and local["other_denominator"] == 12, "local controls")
    print(f"  本机 8B 模型的 {m['provided']} 个决定中，应提醒的 39 项选对 36 项，"
          "48 项应跳过的都误选了提醒。")
    print("  改一个设置就该改变处理的 25 对中，两端都正确的有 0 对。")
    print("  单独检查本地规则，30 次明确设置只写对 10 次，另外 12 次中误授权 1 次。")


def main():
    print(f"已核对 {verify(ROOT)} 份文件。离线复算，不联网、不推理、不发通知。")
    print("\n一、在模拟活动群中，谁真正需要处理这条消息？")
    validate_orders(orders.report())
    print("\n二、新日历图片还没读完，应该立即回答吗？")
    q, outcomes = visit_replay.report()
    check((q["total"], q["subset"], q["instant"], q["checked"], q["late_cards"]) ==
          (20, 10, 4, 10, 8) and outcomes == [6, 10, 12], "visit results")
    check(len(q["timeout_ms"]) == 2 and len(q["progress_ms"]) == 6, "waiting")
    print("\n三、同一句话，用户改了要求，助手会跟着变吗？")
    settings()
    print("\nPASS  三组历史结果与记录一致。已知失败得到保留，不能据此推断真实部署效果。")


if __name__ == "__main__":
    main()
