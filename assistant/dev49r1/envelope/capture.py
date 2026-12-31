"""Collect a finite synthetic trial using an installed package and a virtual clock.

One step is one burst. No provider, real clock, keyboard, network or expected
answers. Trusted local synthetic files only. Strings represent authenticated owner
input here, never arbitrary messages. Head objects update the trusted host index
before this step. They are not session inputs. Use a new output name each time.
"""
import argparse
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import distribution
import json
from pathlib import Path
import re
import sys

import eventlab
from eventlab.ingress import LiveInbox
from eventlab.replay import VERSION, snapshot, verify
from eventlab.session import OwnerInput, Session, Source

# Only load our bundled connector. Input directories never join the search path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from direct_mail import Access, DirectMail
finally:
    sys.path.pop(0)

MODES = ("text", "envelope", "checked")


def check(ok, message):
    if not ok:
        raise ValueError(message)


def fields(pairs):
    data = dict(pairs)
    check(len(pairs) == len(data), "输入有重复字段")
    return data


def validate(case):
    check(type(case) is dict and set(case) == {"id", "steps"}
          and type(case["id"]) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", case["id"]), "样本格式")
    steps = case["steps"]
    check(type(steps) is list and 1 <= len(steps) <= 60, "步数须为 1 至 60")
    for step in steps:
        check(type(step) is list and 1 <= len(step) <= 64, "同批输入数量")
        seen = set()
        for item in step:
            if isinstance(item, dict):
                check(set(item) == {"head","seq","read","push","invalidate"} and type(item["head"]) is str
                      and re.fullmatch("[a-z0-9_-]{1,64}", item["head"])
                      and item["head"] not in seen
                      and (item["seq"] is None or (type(item["seq"]) is int and 0 < item["seq"] < 2**63))
                      and all(type(item[k]) is bool for k in ("read","push","invalidate")), "来源状态格式")
                seen.add(item["head"])
            elif isinstance(item, str):
                check(item.isprintable() and 1 <= len(item) <= 2000, "本人输入必须是单行")
            else:
                check(type(item) is list and len(item) == 4 and type(item[0]) is str
                      and re.fullmatch("[a-z0-9_-]{1,64}", item[0])
                      and item[0] not in ("gate", "case", "digest")
                      and type(item[1]) is int and 0 < item[1] < 2**63
                      and type(item[2]) is bool and type(item[3]) is str and item[3].isprintable()
                      and item[3].strip() and len(item[3]) <= 1997, "来信字段不合约定")


class Clock(LiveInbox):
    time = 0
    cursor = 0
    commands = 0

    def __init__(self, steps, mode):
        super().__init__()
        self.steps = steps
        self.host = {}
        self.mode = mode
        self.port = DirectMail(self, self.host.get)
        self.legacy = Source(self, "inbox") if mode == "text" else None
        self.owner = OwnerInput(self)
        self.advance()

    def clock(self):
        return self.time

    def advance(self):
        self.time = 1000 * self.cursor
        step = self.steps[self.cursor]
        for item in step:
            if isinstance(item, dict):
                self.host[item["head"]] = Access(item["seq"], item["read"], item["push"], item["invalidate"])
        for item in step:
            if isinstance(item, dict):
                continue
            if isinstance(item, str):
                self.commands += 1
                self.owner.post(self.commands, item, timeout=0)
            else:
                key, seq, direct, body = item
                if self.legacy is not None:
                    # Synthetic negative control. It has no reliable recipient.
                    self.legacy.post(key, seq, body, timeout=0)
                else:
                    self.port.deliver(key, seq, direct=direct, body=body, timeout=0)
        self.cursor += 1
        if self.cursor == len(self.steps):
            self.close()

    def pause(self, active, deadline):
        check(not active, "不能启动模型")
        if self.due(self.time):
            return
        if self.cursor < len(self.steps) and (deadline is None or deadline >= 1000 * self.cursor):
            self.advance()
        elif deadline is not None:
            check(deadline > self.time, "计时没有前进")
            self.time = deadline


def trial(case, method, mode):
    box = Clock(case["steps"], mode)
    enabled = mode != "envelope"
    notes = []
    session = Session(box, method, slots=1, receiver=lambda note: notes.append(asdict(note)) is None,
                      capture=True, window=400, track_mail=True, allow_once=True,
                      check_mail=box.port.check if enabled else None)
    summary = session.run(None, max_calls=0)
    check(summary["received"] == sum(not isinstance(x, dict) for s in case["steps"] for x in s) and summary["visible"] == len(notes)
          and summary["calls"] == 0, "收件不完整")
    events, info = snapshot(session)
    check(info["track_mail"] is True and info["allow_once"] is True
          and (info["mail_checks"] is not None) == enabled
          and verify(events, info) == summary, "重放不一致")
    return dict(id=case["id"], notes=notes, summary=summary), info


def collect(source, output, method, mode, audit=None):
    dist = distribution("agent-event-lab")
    check(dist.version == VERSION and Path(eventlab.__file__).resolve() ==
          Path(dist.locate_file("eventlab/__init__.py")).resolve(), "不是这个安装件")
    check(not output.exists() and (audit is None or (not audit.exists() and audit != output)), "请用新文件名")
    raw = source.read_bytes()
    check(0 < len(raw) < 8_000_000, "试用文件大小")
    cases = [json.loads(row, object_pairs_hook=fields) for row in raw.splitlines()]
    for case in cases:
        validate(case)
    check(1 <= len(cases) <= 128 and len(set(c["id"] for c in cases)) == len(cases), "样本个数或重复编号")
    check(mode in MODES, "接线方式")
    trials = [trial(c, method, mode) for c in cases]
    report = dict(version=dist.version, method=method, mode=mode,
                  input_sha256=sha256(raw).hexdigest(), rows=[row for row, _ in trials])
    if audit is not None:
        with audit.open("x", encoding="utf8", newline="\n") as stream:
            json.dump({row["id"]: info for row, info in trials}, stream, ensure_ascii=False)
    with output.open("x", encoding="utf8", newline="\n") as file:
        json.dump(report, file, indent=2, ensure_ascii=False)
    print(dist.version, method, mode, len(trials), "场写出与回放一致", sha256(output.read_bytes()).hexdigest())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("source", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--method", choices=("rule_first", "focus"), default="rule_first")
    p.add_argument("--mode", choices=MODES, default="checked")
    p.add_argument("--audit", type=Path, help="在另一新文件单独保留合成调度和核准决定")
    args = p.parse_args()
    collect(args.source, args.output, args.method, args.mode, args.audit)
