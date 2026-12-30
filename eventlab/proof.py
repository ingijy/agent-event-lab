"""Turn one owned Python process's terminal status into an inbox event.

Each fixed proof is a distinct synthetic task. Replaying a task keeps its key
and revision. This observes neither system-wide activity nor external devices.
Call run_check outside the dispatcher, then post its last four fields.
"""
import json
import subprocess
import sys
import time


_CHECK = """
import json, sys
record = json.load(sys.stdin)
actual, expected = len(record["pages"]), record["expected"]
print(f"{actual}/{expected}")
sys.exit(0 if actual == expected else 23)
"""

# Data travels on stdin. The adapter alone supplies the command and notification.
_PROOFS = {
    True: (b'{"expected":3,"pages":[1,2,3]}', "proof-a", 0, b"3/3",
           "校样甲页数核对通过，应有 3 页，实有 3 页。"),
    False: (b'{"expected":3,"pages":[1,3]}', "proof-b", 23, b"2/3",
            "@我 校样乙页数核对失败，应有 3 页，实有 2 页。请补齐缺页后重新校验。"),
}


def run_check(valid: bool) -> dict:
    """Run one fixed proof. Startup, timeout and evidence errors raise RuntimeError."""
    if type(valid) is not bool:
        raise TypeError("valid must be a bool")
    record, key, expected_code, receipt, value = _PROOFS[valid]
    start = time.perf_counter_ns()
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-S", "-X", "utf8", "-c", _CHECK],
            input=record, capture_output=True, timeout=5, shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("校验进程超时，未生成通知") from None
    except OSError:
        raise RuntimeError("无法运行校验进程，未生成通知") from None
    elapsed = (time.perf_counter_ns() - start) / 1_000_000
    if (result.returncode != expected_code or result.stderr
            or result.stdout not in (receipt + b"\n", receipt + b"\r\n")):
        raise RuntimeError(f"校验回执不符，退出码 {result.returncode}，未生成通知")
    return dict(code=result.returncode, duration_ms=elapsed,
                source="inbox", key=key, seq=1, value=value)


if __name__ == "__main__":
    for valid in (True, False):
        print(json.dumps(run_check(valid), ensure_ascii=False))
