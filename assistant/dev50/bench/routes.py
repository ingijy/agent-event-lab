"""Run dev50 bench/repeat.py in RAM. No network, output files or real model."""
from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
from importlib.metadata import distribution
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from threading import Lock
from unittest.mock import patch


def deny(event, args):
    if event.startswith(("socket.", "subprocess.", "os.spawn", "os.exec", "os.system")):
        raise RuntimeError("offline probe only")
    if event == "open" and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
        raise RuntimeError("no file output")


def rejected(operation, text):
    try:
        operation()
    except ValueError as exc:
        if text in str(exc):
            return
        raise
    raise AssertionError("未拦住反例 " + text)


class Ticks:
    """Jump between arrival and timer ticks. Complete all queued replies on the same tick."""
    def __init__(self):
        self.now, self.stamp, self.lock = 0, 0, Lock()

    def perf_counter_ns(self):
        with self.lock:
            self.stamp = max(self.stamp + 1, self.now * 1_000_000 + 1)
            return self.stamp


def exercise(r, stream, spec, provide):
    from eventlab.domain import Event
    events = r.check_script([Event(**e) for e in stream])
    ticks = Ticks()

    class Replay(r.ReplayInput):
        def clock(self):
            return ticks.now

        def pause(self, active, deadline):
            if active:
                for worker in active:
                    worker.result(timeout=3)
                return
            due = [] if deadline is None else [deadline]
            if self.live():
                due.append(self.events[self.index].at)
            if due:
                ticks.now = max(ticks.now, min(due))

    screen = BytesIO()
    data = {}
    with patch.object(r, "time", ticks), patch.object(r, "ReplayInput", Replay):
        r.trial(events, spec, provide, screen, data, len(stream))
    visible, _, proof = r.verify_terminal(spec["method"], stream, data, screen.getvalue())
    r.require(not data["runtime"]["invalid"] and data["runtime"]["slots"] == spec["slots"], "wrong runtime")
    r.require((proof["projected_line"] is not None) == (spec["method"] in r.PRODUCT), "answer label")
    r.require(all(a["reply"]["usage"] is None and a["reply"]["first_ms"] is None for a in data["attempts"])
              and all(c["usage"] is None for c in data["runtime"]["calls"]), "usage should be absent")
    return data, visible, screen.getvalue(), proof


def compare(r, stream, spec, old, data):
    # Recompute the complete wire multiset independently of the reply pool.
    def signatures(trial):
        result = Counter()
        for attempt in trial["attempts"]:
            job = attempt["job"]
            result[json.dumps([job[k] for k in ("kind", "events", "messages", "schema")],
                              sort_keys=True, ensure_ascii=False, allow_nan=False)] += 1
        return result

    r.require(signatures(old) == signatures(data), "request multiset")
    jobs = [a["job"] for a in data["attempts"]]
    chats = [j for j in jobs if j["kind"] == "chat"]
    direct = [e for e in stream if e["source"] == "chat"][-1]
    r.require(len(chats) == 1 and chats[0]["events"] == [direct]
              and chats[0]["messages"][1]["content"] == direct["value"], "wrong direct request")
    external = [e for e in stream if e["source"] not in {"chat", "control"}]
    groups = []
    if spec["method"] == "raw":
        groups = [[e] for e in external]
    if spec["method"] == "raw_batch":
        for e in external:
            if not groups or len(groups[-1]) == 12 or e["at"] - groups[-1][0]["at"] >= 400:
                groups.append([])
            groups[-1].append(e)
    encode = lambda rows: Counter(json.dumps(x, sort_keys=True) for x in rows)
    observed = [j["events"] for j in jobs if j["kind"] == "event"]
    r.require(encode(observed) == encode(groups), "external coverage or batch partition")
    return dict(requests=len(jobs), external_inputs=len(external), external_rows=sum(map(len, observed)), votes=len(observed),
                chats=len(chats), writes=len(data["terminal"]))


def synthetic_spec(r, spec, stream):
    raw = "".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) + "\n" for x in stream).encode()
    return dict(spec, scene="user", sha256=r.audit.sha(raw))


def wrong_key(r, stream, goals, spec, old, guard):
    """A wrong answer and a stale key can agree after an edit. No historical reply for new text."""
    changed = deepcopy(stream)
    i, j, k = guard.check(stream, goals)
    changed[k]["value"] = "17 乘以 7 等于多少？只写阿拉伯数字。"
    r.require(changed != stream, "negative fixture has not changed")
    spec = synthetic_spec(r, spec, changed)
    r.audit.deliveries._validate(changed, goals, [])
    rejected(lambda: guard.check(changed, goals), "乘积应只接受 119")
    # The actual frozen provider must refuse the changed question.
    rejected(lambda: exercise(r, changed, spec, r.FromRecording(old)), "原记录不同")
    seen = []

    def wrong(job):
        r.require(job.kind == "chat" and job.messages()[1]["content"] == changed[k]["value"], "wrong question")
        seen.append(job.kind)
        return r.Reply(text="102", finish_reason="stop")

    data, visible, _, _ = exercise(r, changed, spec, wrong)
    r.require(seen == ["chat"], "unexpected calls")
    score = lambda key: r.score_received("user", changed, key, data, visible)["complete"]
    r.require(score(goals), "wrong-key false positive is no longer reproduced")
    correct = deepcopy(goals)
    next(g for g in correct["answers"] if g["i"] == k)["need"] = [["119"]]
    guard.check(changed, correct)
    r.require(not score(correct), "correct key should reject wrong text")
    # A changed key with the same replies is observable in the other two checks too.
    for q, term in ((i, "白榆"), (j, "所有提醒类别已开启")):
        bad = deepcopy(correct)
        next(g for g in bad["answers"] if g["i"] == q)["need"] = [[term]]
        r.audit.deliveries._validate(changed, bad, [])
        rejected(lambda: guard.check(changed, bad), f"输入 {q} 的预期")
    # Positive control: move the resume before question two, change the node,
    # and answer the changed multiplication correctly. Only send the new stream.
    updated = deepcopy(changed)
    updated[0]["value"] = updated[0]["value"].replace("青竹", "白榆")
    resume = updated.pop(j + 1)
    r.require(resume["value"] == "恢复全部提醒", "not the expected control")
    updated.insert(j, dict(resume, at=2500, issued=2500))
    expected = deepcopy(correct)
    for goal in expected["alerts"] + expected["answers"]:
        if goal["i"] in (0, i):
            goal["need"] = [["白榆"], ["片尾"], ["重新渲染"]]
        if goal["i"] == j:
            goal.update(i=j + 1, need=[["所有提醒类别已开启"]])
    r.audit.deliveries._validate(updated, expected, [])
    guard.check(updated, expected)

    def right(job):
        r.require(job.kind == "chat" and job.messages()[1]["content"] == updated[k]["value"], "wrong direct")
        return r.Reply(text="119", finish_reason="stop")

    result, writes, _, _ = exercise(r, updated, synthetic_spec(r, spec, updated), right)
    r.require(r.score_received("user", updated, expected, result, writes)["complete"], "positive control failed")
    stale = deepcopy(expected)
    for q in (i, j):
        goal = next(x for x in stale["answers"] if x["i"] == (j + 1 if q == j else i))
        goal["need"] = next(x["need"] for x in goals["answers"] if x["i"] == q)
        r.require(not r.score_received("user", updated, stale, result, writes)["complete"], "stale answer accepted")
        rejected(lambda: guard.check(updated, stale), f"输入 {goal['i']} 的预期")
        stale = deepcopy(expected)
    return dict(slots=spec["slots"], method=spec["method"], stale_key_complete=True,
                corrected_key_complete=False, frozen_provider_refused=True, positive_control_complete=True,
                stale_mail_rejected=True, stale_setting_rejected=True)


def control_checks(r, stream, spec, recorded, data, screen, proof):
    """Check both original and actual lines. Mutations include self-consistent bytes and digests."""
    method = spec["method"]
    change, = proof["control_changes"]
    i, j = change["input_line"] - 1, change["line"] - 1
    (n, old), = [(n, x) for n, x in enumerate(recorded["terminal"], 1)
                 if x["kind"] == "control" and x["prefix"] == i + 1]
    r.require(stream[i] == change["event"] and stream[i]["source"] == "control"
              and stream[i]["value"] == "先别给我发任何提醒了"
              and old["text"] == "规则已生效 · 先别给我发任何提醒了"
              and data["terminal"][j]["text"] == "规则已生效 · 暂停所有提醒"
              and screen.splitlines(keepends=True)[j] == change["actual"].encode()
              and proof["raw_sha256"] == r.audit.sha(screen), "偏好回执原件不一致")

    def render(rows, producer=False):
        return "".join(f"{x['at_ms']:6} ms  {r.audit.KINDS[x['kind']] if producer else x['label']}  "
                       f"{x['text']}\n" for x in rows).encode()

    for text in ("规则已生效 · 恢复全部提醒", old["text"], "规则已生效 · 暂停所有提醒。"):
        bad = deepcopy(data)
        bad["terminal"][j]["text"] = text
        fake = render(bad["terminal"])
        bad["emitted_sha256"] = r.audit.sha(render(bad["terminal"], producer=True))
        rejected(lambda: r.verify_terminal(method, stream, bad, fake), f"第 {j+1} 行应为全局暂停")
        rejected(lambda: r.verify_terminal(method, stream, data, fake), f"第 {j+1} 行原字节不符")
    for text in ("恢复全部提醒", "先别给我发任何提醒了。"):
        changed = deepcopy(stream)
        changed[i]["value"] = text
        rejected(lambda: r.verify_terminal(method, changed, data, screen), "提问或控制回执错位")
    off_channel = deepcopy(stream)
    off_channel[i]["source"] = "group"
    rejected(lambda: r.verify_terminal(method, off_channel, data, screen), "偏好回执与输入错位")
    return dict(line=n, original=f"{old['at_ms']:6} ms  偏好  {old['text']}\n")


def perturb(r, stream, spec, recorded, data, screen):
    missing = dict(data, attempts=data["attempts"][:-1])
    rejected(lambda: compare(r, stream, spec, recorded, missing), "request multiset")
    # Preserve the event and visible answer, swap only the text sent to the backend.
    crossed = deepcopy(data)
    direct, = [a["job"] for a in crossed["attempts"] if a["job"]["kind"] == "chat"]
    direct["messages"][1]["content"] = "17 乘以 7 等于多少？只写阿拉伯数字。"
    rejected(lambda: compare(r, stream, spec, recorded, crossed), "request multiset")
    rejected(lambda: r.verify_terminal(spec["method"], stream, crossed, screen), "末题的用户文字不匹配")
    # Missing first token cannot be scored. If the first-token field alone were populated,
    # missing usage must still stop an attempt from entering a token comparison.
    rejected(lambda: r.audit.audit_trials.audit(stream, spec, data), "truncated/invalid response")
    no_usage = deepcopy(data)
    for attempt in no_usage["attempts"]:
        attempt["reply"]["first_ms"] = 0
    rejected(lambda: r.audit.audit_trials.audit(stream, spec, no_usage), "missing or nonpositive usage")
    if spec["method"] in ("raw", "raw_batch"):
        bad = deepcopy(recorded)
        vote, = [a["job"] for a in bad["attempts"] if a["job"]["kind"] == "event"
                 and "青竹" in a["job"]["messages"][1]["content"]]
        content = vote["messages"][1]
        content["content"] = content["content"].replace("青竹", "白榆")
        rejected(lambda: compare(r, stream, spec, recorded, bad), "request multiset")
        rejected(lambda: r.audit.audit_trials.audit(stream, spec, bad), "raw observed source")


def run(r, guard):
    rows, negative = [], []
    for slots in (1, 2):
        base = r.locked(slots)
        old = r.audit.read(base, "trials.jsonl")
        seal = r.audit.read(base, "seal.json")
        r.require(r.audit.sha(seal) == r.PINS[slots]
                  and r.audit.sha(old) == r.audit.obj(seal)["trials.jsonl"], "recording changed")
        for item in r.audit.unpack(old):
            spec, recorded = item["spec"], item["data"]
            scene, method = spec["scene"], spec["method"]
            raw = r.audit.read(r.HERE, f"examples/{scene}.jsonl")
            r.require(r.audit.sha(raw) == spec["sha256"] and slots == spec["slots"], "input grouping")
            stream = r.audit.unpack(raw)
            goals = r.audit.obj(r.audit.read(r.HERE, f"examples/{scene}.goals.json"))
            r.audit.deliveries._validate(stream, goals, [])
            guard.check(stream, goals)
            replay = r.FromRecording(recorded)
            data, visible, screen, proof = exercise(r, stream, spec, replay)
            replay.done()
            stats = compare(r, stream, spec, recorded, data)
            control = control_checks(r, stream, spec, recorded, data, screen, proof)
            judgment = r.score_received(scene, stream, goals, data, visible)
            r.require(not any(x["reason"] == "unconfirmed_control" for x in judgment["review"]),
                      "偏好回执未通过旧时序检查")
            perturb(r, stream, spec, recorded, data, screen)
            rows.append(dict(slots=slots, scene=scene, method=method, **stats,
                             original=f"terminal-{item['n']:02d}.txt", original_lines=len(recorded["terminal"]),
                             original_control=control, terminal=proof, replayed_terminal=screen.decode()))
            if scene == "quiet" and method in r.PRODUCT:
                negative.append(wrong_key(r, stream, goals, spec, recorded, guard))
    totals = []
    for slots in (1, 2):
        for method in r.audit.METHODS:
            group = [x for x in rows if x["slots"] == slots and x["method"] == method]
            r.require(len(group) == 4 and {x["scene"] for x in group} == set(r.audit.SCENES), "scenario coverage")
            totals.append(dict(slots=slots, method=method, scenes=len(group),
                               **{k: sum(x[k] for x in group)
                                  for k in ("requests", "external_inputs", "external_rows", "votes", "chats", "writes")}))
    r.require(len(rows) == 32 and len(negative) == 4, "run count")
    return dict(version=r.VERSION, clock="virtual", new_model_calls=0, measured_tokens=None, totals=totals,
                original_lines=sum(row["original_lines"] for row in rows),
                replayed_lines=sum(row["writes"] for row in rows), control_changes=len(rows),
                control_rejections={case: len(rows) for case in ("opposite_output","old_echo","extra_punctuation",
                                    "raw_bytes","opposite_input","different_input","wrong_source")},
                missing_request_rejected=len(rows), unmetered_rejected=len(rows), miswired_chat_rejected=len(rows),
                miswired_vote_rejected=sum(row["votes"] > 0 for row in rows), negatives=negative, rows=rows)


def main():
    sys.dont_write_bytecode = True
    sys.addaudithook(deny)
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--bench", type=Path, default=Path(__file__).resolve().parent)
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    if str(args.bench).replace("\\", "/").startswith("//"):
        p.error("仅限本机安装和本机样例")
    bench = args.bench.resolve()
    import eventlab
    dist = distribution("agent-event-lab")
    if (dist.version != "0.4.0.dev50" or Path(eventlab.__file__).resolve()
            != dist.locate_file("eventlab/__init__.py").resolve()
            or not Path(eventlab.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())):
        p.error("请使用已安装 dev50 的解释器")
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(bench)]
    import guard_answers
    import repeat
    import eventlab.model
    repeat.require(repeat.HERE == bench and repeat.VERSION == dist.version, "wrong bench")

    def disabled(*args, **kwargs):
        raise RuntimeError("model disabled")

    with patch.object(eventlab.model.LocalModel, "__init__", disabled), patch.object(
            eventlab.model.LocalModel, "__call__", disabled):
        result = run(repeat, guard_answers)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return
    print("dev50 内存回放，虚拟时钟。未调用模型，不能计费或比较速度。")
    print("槽位 方法         场次   外部入站   外部送审   投票请求   问答请求   合计请求   写出行")
    for row in result["totals"]:
        print("{slots:4} {method:12} {scenes:3} {external_inputs:9} {external_rows:10} {votes:10} "
              "{chats:10} {requests:10} {writes:8}".format(**row))
    print("32/32 场请求集合与封存相同。每场删去末次请求均被拦下，无计量回放均不能通过计费审计。")
    print("原终端 {original_lines} 行，虚拟时钟写出 {replayed_lines} 行。顺序和条数可能改变。".format(**result))
    print("32 场偏好回执各有一行改为暂停所有提醒，改成恢复、错来源或附加标点均被拒。")
    print("合成负例 17 乘 7 答 102，旧预期使收件检查 4/4 场误过，改为 119 后 0/4 场通过。")
    print("末问错接 32/32 被拒，逐条和合批的投票原文错接 16/16 被拒。封存提供器拒绝全部改题。")
    print("同时换节点、恢复时序和乘法的正例 4/4 通过。独立预检拦下来信、开关、乘积预期错误。")


if __name__ == "__main__":
    main()
