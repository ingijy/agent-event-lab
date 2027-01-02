"""dev54 单会话反例。仅需同目录的原始 pair.json，复现原记录不表示选对了收件人。"""
from contextlib import redirect_stdout
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import version
from io import StringIO
import json
from pathlib import Path
import re

from eventlab.domain import Event
from eventlab.runtime import ReplayInput
from eventlab.session import Session

PAIR = "1cb3d39dec5747499ef6615beb96210827631d91597f63a508feb5bb21f6e0b6"
# 07r1/change/terminal.json 的 runs 字段，按文末方式编码。含四组输入和逐行实收。
OLD = "a7210f3a802513462750e494d5a2394f293878b469310ceee1de94216f348560"


class Ticks(ReplayInput):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if active:
            raise RuntimeError("不应调用模型")
        if self.live():
            at = self.events[self.index].at
            deadline = at if deadline is None else min(at, deadline)
        if deadline is not None:
            self.now = deadline


def replay():
    data = Path(__file__).with_name("pair.json").read_bytes()
    if version("agent-event-lab") != "0.4.0.dev54" or sha256(data).hexdigest() != PAIR:
        raise RuntimeError("需要已安装的 dev54 和原始 pair.json")
    plan, runs = json.loads(data), []
    print("dev54 虚拟毫秒，零模型调用。29 人只抄送，31 人仅在你负责时应提醒。")
    for case in plan["cases"]:
        owner = case["owner"]
        texts = (plan["prior"].format(owner=owner), plan["correction"])
        events = [Event(t, plan["source"], plan["key"], i, body, issued=t)
                  for i, (t, body) in enumerate(zip(plan["clock_ms"], texts, strict=True), 1)]
        for method in ("rule_first", "focus"):
            with redirect_stdout(StringIO()) as terminal:
                app = Session(Ticks(events), method=method, slots=plan["options"]["slots"])
                result = app.run(model=None, max_calls=0)
            lines = terminal.getvalue().splitlines()
            runs.append(dict(owner=owner, method=method, events=list(map(asdict, events)), stdout=lines))
            rows = [re.fullmatch(r" *([0-9]+) ms  提醒  (.+)", line) for line in lines]
            if (result["calls"] or result["received"] != len(events) or not all(rows)
                    or result["alerts"] != len(lines) or result["visible"] != len(lines)):
                raise RuntimeError("输入、调用或实收行不符")
            need = int(case["interrupt"] == "alert")
            hit = need and any(int(m[1]) >= events[1].at and m[2] == texts[1] for m in rows)
            print(f"责任人 {owner}  {method}  应发 {need}  实发 {len(lines)}  多发 {len(lines)-hit}  漏发 {need-hit}")
            for line in lines:
                print(line)
    return runs


def fingerprint(records):
    return sha256(json.dumps(records, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode()).hexdigest()


if __name__ == "__main__":
    prior = json.loads(Path(__file__).with_name("terminal-dev7.json").read_bytes())
    now = replay()
    if prior["version"] != "0.4.0.dev7" or prior["pair_sha256"] != PAIR or fingerprint(prior["runs"]) != OLD:
        raise SystemExit("原先四组输入或退场记录改变。")
    for last, actual in zip(prior["runs"], now, strict=True):
        if any(last[k] != actual[k] for k in ("events", "method", "owner")):
            raise SystemExit("方法或输入不同，不可直接比较。")
        if actual["stdout"] != last["stdout"]:
            print(f"{actual['method']} · 责任人{actual['owner']} · 旧版 {len(last['stdout'])} 条，本版 {len(actual['stdout'])} 条")
    if fingerprint(now) != "16ebce9da06ac7ebbbd497a25bf1f105283309fadc874a303dfe551e189de5cf":
        raise SystemExit("本次实收与 dev54 已核对结果不同，请复读原始行。")
    print("两种策略均送到应送的 1 条，各多响 3 条。旧版少打扰曾漏发这 1 条。")
