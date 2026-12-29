"""Fixed, synthetic-only acceptance check. No interactive or external inputs."""
import argparse
from datetime import datetime, timezone
from pathlib import Path

from .record import write_line
from .try_live import demo, prepare


def check(path):
    with path.open("x", encoding="utf-8", newline="\n") as f:
        for cold in (True, False, False, True):
            now = datetime.now(timezone.utc).isoformat()
            lanes = prepare(8, "请关注群里关于展台的请求", "只说出红色的英文。")
            try:
                record = demo(lanes, cold=cold)
            except Exception as exc:
                write_line(f, cold=cold, started=now, error=type(exc).__name__)
                raise
            write_line(f, cold=cold, started=now, error=None, **record)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    check(parser.parse_args().out)
