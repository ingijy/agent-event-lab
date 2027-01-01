"""Deliver fresh receipts through PersonalInbox. Never edit the original controls."""
from dataclasses import asdict
from hashlib import sha256
import argparse
import json
from pathlib import Path
import sys

from eventlab.session import LiveInbox, OwnerInput
from eventlab.replay import VERSION
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from capture import Clock, fields, validate
    from personal import PersonalInbox, local_view
finally:
    sys.path.pop(0)


class PersonalClock(Clock):
    """Keep the original synthetic timing and feed. Only change the application."""
    def __init__(self, steps, method, receiver):
        LiveInbox.__init__(self)
        self.host, self.steps, self.legacy = {}, steps, None
        self.owner = OwnerInput(self)
        self.port = PersonalInbox(self, self.host.get, method=method, receiver=receiver,
                                  allow_once=True, capture=True)
        self.advance()


def trial(case, method):
    validate(case)
    notes = []
    box = PersonalClock(case["steps"], method, lambda note: notes.append(asdict(note)) is None)
    result = box.port.run()
    events, info = box.port.snapshot()
    view = local_view(events, info)
    if notes != view or len(notes) != result["visible"] or result["calls"]:
        raise RuntimeError("实际显示和标准回放不同")
    return dict(id=case["id"], notes=notes, summary=result), info


def collect(path, method):
    raw = path.read_bytes()
    if not 0 < len(raw) < 8_000_000:
        raise ValueError("请用小型合成输入")
    cases = [json.loads(line, object_pairs_hook=fields) for line in raw.splitlines()]
    if not 1 <= len(cases) <= 128 or len({r["id"] for r in cases}) != len(cases):
        raise ValueError("请核对会话数量和编号")
    records = [trial(case, method) for case in cases]
    return (dict(version=VERSION, method=method, mode="personal", input_sha256=sha256(raw).hexdigest(),
                 rows=[row for row, _ in records]), {row["id"]: info for row, info in records})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("source", type=Path, help="仅限可信本机合成输入，包含本人指令")
    cli.add_argument("output", type=Path, help="新文件名")
    cli.add_argument("--method", choices=("rule_first","focus"), default="rule_first")
    args = cli.parse_args()
    if args.output.exists():
        cli.error("保留原件，请换新文件名")
    result, _ = collect(args.source, args.method)
    with args.output.open("x", encoding="utf8", newline="\n") as out:
        json.dump(result, out, indent=2, ensure_ascii=False)
    print(VERSION, args.method, len(result["rows"]), "场重新实收与标准回放一致",
          sha256(args.output.read_bytes()).hexdigest())
