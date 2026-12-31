"""Replay 16 sealed replies through dev49 Session. No network or model provider."""
import argparse
from bisect import bisect_left
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from itertools import zip_longest
import json
from pathlib import Path
from threading import Event as Signal

import eventlab
from eventlab.domain import Event
from eventlab.model import Reply
from eventlab.runtime import ReplayInput
from eventlab.session import Session


PINS = {1: "4f764c3dcaef3cc087bead72d26ab9855f7011dc33dbdce57836e125992e7357",
        2: "870322bb1207590650c7491c3fdaab71caff9a139efe3823158ba614a448bfe4"}
LABELS = {"push": "提醒", "answer": "答复", "preview": "预览", "control": "偏好",
          "question": "提问", "calendar": "日历"}
MS = 1_000_000


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def read(path, digest):
    require(path.resolve() == path and path.is_file() and path.stat().st_size <= 16 << 20,
            "请提供完整的本机封存文件")
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == digest, "封存摘要不一致 " + path.name)
    return raw


def recordings(bench):
    require(not str(bench).replace("\\", "/").startswith("//"), "仅接受本机 bench")
    bench = Path(bench).resolve()
    for slots, pin in PINS.items():
        base = bench / "evidence" / f"s{slots}"
        seal = json.loads(read(base / "seal.json", pin))
        rows = read(base / "trials.jsonl", seal["trials.jsonl"])
        left = {(s, m) for s in ("quiet", "desk", "mixed", "rush") for m in ("rule_first", "focus")}
        for raw in rows.splitlines():
            trial = json.loads(raw)
            spec, data = trial["spec"], trial["data"]
            scene, method = spec["scene"], spec["method"]
            if method not in ("rule_first", "focus"):
                continue
            require((scene, method) in left and spec["slots"] == slots, "场次或档位不同")
            left.remove((scene, method))
            raw_events = read(bench / "examples" / (scene + ".jsonl"), spec["sha256"])
            events = [Event(**json.loads(x)) for x in raw_events.splitlines()]
            name = f"terminal-{trial['n']:02d}.txt"
            saved = "".join(f"{r['at_ms']:6} ms  {LABELS[r['kind']]}  {r['text']}\n"
                            for r in data["terminal"])
            require(saved.encode() == read(base / name, seal[name]), "原终端与结构化记录不符")
            require(len(data["attempts"]) == 1 and data["attempts"][0]["job"]["kind"] == "chat",
                    "只支持单次普通提问")
            yield spec, data, events, name
        require(not left, "封存场次缺失")


class Tape(ReplayInput):
    """Use recorded wake-up ticks without imposing any output on Session."""
    def __init__(self, events, data):
        super().__init__(events)
        self.call = data["attempts"][0]
        self.end = self.call["end_ns"] // MS
        self.now = 0
        self.ticks = sorted({t // MS for t in data["accepted_ns"]} |
                            {r["at_ms"] for r in data["terminal"]
                             if r["kind"] in ("push", "answer", "preview")} |
                            {self.end, self.call["start_ns"] // MS})
        self.release = Signal()
        self.matched = 0

    def clock(self):
        return self.now

    def reply(self, job):
        request = dict(kind=job.kind, events=[asdict(e) for e in job.events], messages=job.messages(),
                       schema=job.response_schema() if job.kind == "event" else None)
        expected = {k: v for k, v in self.call["job"].items() if k != "ready"}
        require(not self.matched and json.dumps(request, sort_keys=True) == json.dumps(expected, sort_keys=True),
                "请求与封存不同，未返回应答")
        self.matched = 1
        require(self.release.wait(3), "回放未获释放")
        reply = self.call["reply"]
        return Reply(text=reply["text"], finish_reason=reply["finish_reason"])

    def pause(self, active, deadline):
        due = [deadline] if deadline is not None else []
        if self.live():
            due.append(self.events[self.index].at)
        if active:
            due.append(self.end)
        if not due:
            return
        tick = max(self.now, min(due))
        i = bisect_left(self.ticks, tick)
        self.now = self.ticks[i] if i < len(self.ticks) else tick
        if active and self.now >= self.end:
            self.release.set()
            for task in active:
                task.result(timeout=3)


def target(tape, data):
    # Old parser names differ from the API. Keep the visible Chinese labels.
    names = {"question":"chat", "calendar":"screen"}
    question, = tape.call["job"]["events"]
    index, = [n for n, item in enumerate(tape.events, 1) if asdict(item) == question]
    rows, changes = [], []
    for n, r in enumerate(data["terminal"], 1):
        kind, text, prefix = r["kind"], r["text"], r["prefix"]
        label = LABELS[kind]
        if kind == "answer" and prefix >= index and text == tape.call["reply"]["text"]:
            label = "只读答复"
        if kind == "control":
            require(type(prefix) is int and 0 < prefix <= len(tape.events), f"第 {n} 行偏好前缀无效")
            event = tape.events[prefix-1]
            require(event.source == "control" and text == "规则已生效 · " + event.value,
                    f"第 {n} 行封存控制原文或前缀不一致")
            if event.value == "先别给我发任何提醒了":
                changes.append(dict(line=n, input_line=prefix, event=asdict(event),
                                    original=f"{r['at_ms']:6} ms  {label}  {text}\n"))
                text = "规则已生效 · 暂停所有提醒"
        rows.append(dict(kind=names.get(kind, kind), label=label, text=text, prefix=prefix))
    require(sum(r["label"] == "只读答复" for r in rows) == 1, "普通对话定位不唯一")
    require(len(changes) == 1, "每场封存应只有一次该暂停指令")
    return rows, changes[0]


def compare(expected, shown):
    for n, (old, new) in enumerate(zip_longest(expected, shown), 1):
        if old != new:
            raise ValueError(f"第 {n} 行，期望 {old}，实际 {new}")


def negatives(expected, shown, control):
    """Mutate copies of one successful trial, including the opposite control."""
    i, = [i for i, r in enumerate(shown) if r["label"] == "只读答复"]
    c = control["line"] - 1
    for j, change in ((i, dict(text=shown[i]["text"]+"。")), (i, dict(prefix=shown[i]["prefix"]-1)),
                      (c, dict(text="规则已生效 · 恢复全部提醒")),
                      (c, dict(text="规则已生效 · 先别给我发任何提醒了")),
                      (c, dict(prefix=shown[c]["prefix"]+1))):
        changed = list(shown)
        changed[j] = dict(shown[j], **change)
        try:
            compare(expected, changed)
        except ValueError as exc:
            require(str(exc).startswith(f"第 {j+1} 行，"), "反例未定位到改动行")
            continue
        raise AssertionError(f"没有发现反例 {change}")


def compare_release(previous, shown, baseline, control):
    """Keep the historical verdict separate from regression on this release."""
    verdict = None
    try:
        compare(previous, shown)
    except ValueError as exc:
        verdict = str(exc)
    if baseline is None:
        require(verdict is None, verdict)
        return None
    require(verdict is not None, "旧版差异发生改变，请重新核对，不能沿用旧结论")
    compare(baseline, shown)
    # Match an unchanged control by both label and text, not by its old index.
    original = control["line"]
    entry = previous[original - 1]
    actual, = [i for i, r in enumerate(shown, 1) if r == entry]
    control.update(previous_line=original, line=actual)
    # Account for every old line independent of the new clock prefix and order.
    def keys(items):
        return Counter((r["kind"], r["label"], r["text"]) for r in items)
    before, after = keys(previous), keys(shown)
    extra = list((after - before).elements())
    lost = list((before - after).elements())
    require(not lost and len(extra) == 1 and extra[0][0] == "push", "实收差额变化")
    return dict(first_difference=verdict, extra=extra, lost=lost, original=previous,
                observed=shown, verdict="changed")


def replay(spec, data, events, verify_negatives, baseline=None):
    tape = Tape(events, data)
    expected, control = target(tape, data)
    shown, raw = [], []

    def receive(note):
        line = note.line()
        require(line == f"{note.at:6} ms  {note.label}  {note.text}\n", "终端格式改变")
        require(type(note.admitted) is int and note.admitted == len(session.events) == tape.index,
                "受理前缀不同")
        shown.append(dict(kind=note.kind, label=note.label, text=note.text, prefix=note.admitted))
        raw.append(line)
        return True

    session = Session(tape, spec["method"], slots=spec["slots"], receiver=receive, capture=True)
    try:
        run = session.run(tape.reply, max_calls=1)
    finally:
        tape.release.set()
    require(run["received"] == len(events) and session.events == [asdict(e) for e in events], "输入改变")
    require(run["calls"] == tape.matched == 1 and not any(run[k] for k in
            ("conflicts","unrecognized","retried_personal")), "请求或入站情况异常")
    require(run["visible"] == len(shown) and run["by_kind"] == dict(Counter(r["kind"] for r in shown)),
            "接收器与汇总不一致")
    difference = compare_release(expected, shown, baseline, control)
    control["actual"] = raw[control["line"]-1]
    if verify_negatives:
        negatives(expected if baseline is None else baseline, shown, control)
    return shown, control, "".join(raw), difference


def check(bench):
    trials, counts = [], Counter()
    observed = json.loads(read(Path(__file__).resolve().with_name("实收差异.json"),
                               "9693af64c3b3f569db3f0f05b7a66d54b8c55bcce787e90d13c3e9ebbf357e3f"))
    require(observed["version"] == "0.4.0.dev49", "实收版本有误")
    known = observed["observations"].copy()
    changes = {}
    for spec, data, events, name in recordings(bench):
        try:
            key = f"{spec['slots']}-{spec['method']}-{spec['scene']}"
            rows, control, raw, difference = replay(spec, data, events, True, known.pop(key, None))
            if difference:
                changes[key] = difference
        except Exception as exc:
            raise ValueError(f"s{spec['slots']} {spec['method']} {spec['scene']} {name}，{exc}") from exc
        counts.update(r["kind"] for r in rows)
        line, = [i for i, r in enumerate(rows, 1) if r["label"] == "只读答复"]
        trials.append(dict(scene=spec["scene"], method=spec["method"], slots=spec["slots"],
                           original=name, lines=len(rows), readonly_line=line, control_change=control,
                           replayed_sha256=sha256(raw.encode()).hexdigest(), replayed_terminal=raw))
    require(not known and len(changes) == 4 and len(trials) == 16 and sum(counts.values()) == 214 and counts["notice"] == 0
            and counts["chat"] == 48 and counts["screen"] == 8, "场次或收件分母改变")
    return dict(release_reproduced=True, identical_to_history=not changes, differences=changes,
                same_after_label_and_control_mapping=len(trials)-len(changes), requests=len(trials), original_lines=210, replayed_lines=sum(counts.values()),
                read_only=len(trials), kind_names=counts["chat"]+counts["screen"], notices=counts["notice"],
                control_changes=len(trials), unchanged_text=210-len(trials), extra_interrupts=len(changes),
                rejected=["text","prefix","opposite_control","old_echo","control_prefix"],
                new_model_calls=0, trials=trials)


if __name__ == "__main__":
    from importlib.metadata import distribution
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--bench", type=Path, required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    dist = distribution("agent-event-lab")
    require(dist.version == "0.4.0.dev49" and Path(eventlab.__file__).resolve() ==
            dist.locate_file("eventlab/__init__.py").resolve(), "请使用已安装 dev49 的解释器")
    report = check(args.bench)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("旧请求匹配 16/16。旧版 210 行，本版 214 行。按公开映射后 12/16 场完全一致，4 场有变化。")
        print("少打扰在 mixed、rush 两场的两档均误弹备份完成，共多响 4 次。补页提醒提前，1 场顺序变化。")
        print("194 行正文不变，16 行暂停回执、16 个只读标签、56 个类别映射。原文、前缀和相反命令反例均已拒绝。")
        print("沿用原应答与记录的时钟，未调用模型，不比较速度或费用。")
        print("本版实收复算通过，旧版差异保留。")
