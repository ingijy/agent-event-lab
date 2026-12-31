"""只读复查已封存的逐条和合批请求。不导入产品或评分器，不调用服务。"""
from argparse import ArgumentParser
from collections import Counter, defaultdict, deque
from hashlib import sha256
import json
from pathlib import Path

PINS = {
    "s1": "4f764c3dcaef3cc087bead72d26ab9855f7011dc33dbdce57836e125992e7357",
    "s2": "870322bb1207590650c7491c3fdaab71caff9a139efe3823158ba614a448bfe4",
}
MS = 1_000_000
LABEL = dict(push="提醒", answer="答复", preview="预览", control="偏好",
             failure="失败", invalid="无效", question="提问", calendar="日历")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def checked(path, digest):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == digest, f"文件版本不符 {path.name}")
    return raw


def rows(raw):
    return [json.loads(line) for line in raw.splitlines()]


def key(row):
    return tuple(row[k] for k in ("at", "source", "key", "seq", "issued", "value"))


def fingerprint(job):
    # 模型消息和结构约束，不含调度时刻或内部业务编号。
    return sha256(json.dumps([job["messages"], job["schema"]], ensure_ascii=False,
                             separators=(",", ":")).encode()).hexdigest()


def original(events, i, aliases):
    e = events[i]
    src = e["source"]
    alias = aliases.setdefault((src, e["key"]), len(aliases)+1)
    result = [src, alias, e["seq"], e["issued"], e["value"]]
    if src == "group":
        result.append({"关注词": ""})
    elif src in ("screen", "organizer"):
        prior = [(x["issued"], x["value"]) for x in events[:i] if x["source"] in ("screen", "organizer")]
        result.append({"此前地点": list(max(prior)) if prior else None})
    elif src == "probe":
        prior = [x["value"] for x in events[:i] if x["source"] == src and x["key"] == e["key"]]
        result.append({"前两次读数": prior[-2:]})
    else:
        require(src == "inbox", "本次未约定的输入类型")
    return result


def terminal(data, screen):
    lines = data["terminal"]
    rendered = "".join(f"{x['at_ms']:6} ms  {LABEL[x['kind']]}  {x['text']}\n" for x in lines)
    require(rendered.encode() == screen, "终端原字节不符")
    prior = prefix = 0
    accepted = data["accepted_ns"]
    for x in lines:
        p, done = x["prefix"], x["done_ns"]
        require(prior <= done <= data["elapsed_ns"] and x["done_ms"] == done/MS
                and prefix <= p <= len(accepted) and (not p or accepted[p-1] <= done)
                and (p == len(accepted) or done <= accepted[p]), "终端时间与入站记录矛盾")
        prior, prefix = done, p
    return [x for x in lines if x["kind"] == "push"]


def inspect(row, events, goals, screen, prompts):
    data, spec = row["data"], row["spec"]
    method, scene = spec["method"], spec["scene"]
    accepted = data["accepted_ns"]
    require(len(events) == len(accepted) and accepted == sorted(accepted), "入站数或顺序不符")
    pushes = terminal(data, screen)
    calls = data["attempts"]
    counters = Counter()
    positions, background, questions = defaultdict(deque), [], []
    for i, event in enumerate(events):
        if event["source"] == "chat":
            questions.append(i)
        elif event["source"] != "control":
            positions[key(event)].append(i)
            background.append(i)
    require(len(questions) == 3, "本人提问数")
    targets = {g["i"]: g for g in goals["alerts"]}
    require(set(targets).issubset(background), "目标未定位到原件")
    traces, groups, usage, chat = {}, [], 0, []
    for j, call in sorted(enumerate(calls), key=lambda pair: pair[1]["start_ns"]):
        job, reply = call["job"], call["reply"]
        msgs, items = job["messages"], job["events"]
        start, end = call["start_ns"], call["end_ns"]
        require(0 <= start < end <= data["elapsed_ns"] and reply["finish_reason"] == "stop"
                and [m["role"] for m in msgs] == ["system", "user"], "调用记录不完整")
        bill = tuple(reply["usage"])
        require(len(bill) == 2 and min(bill) > 0, "缺账单")
        usage += sum(bill)
        counters[job["kind"], job["ready"], len(items), sum(len(m["content"].encode()) for m in msgs), bill] += 1
        if job["kind"] == "chat":
            q = questions[-1]
            require(items == [events[q]] and msgs[1]["content"] == events[q]["value"]
                    and accepted[q] <= start, "末题不是独立提问")
            chat.append(q)
            continue
        require(job["kind"] == "event" and 1 <= len(items) <= (1 if method == "raw" else 12),
                "事件调用或批大小异常")
        identifier = fingerprint(job)
        prompts[identifier] = dict(messages=msgs, schema=job["schema"])
        payload, votes = json.loads(msgs[1]["content"]), json.loads(reply["text"])
        labels = [str(i+1) for i in range(len(items))]
        schema = job["schema"]
        require(list(payload) == labels and set(votes) == set(labels) and schema["required"] == labels
                and not schema["additionalProperties"] and set(schema["properties"]) == set(labels)
                and all(set(schema["properties"][k]["enum"]) == {"是", "否"} for k in labels),
                "投票形状或约束不符")
        group, aliases = [], {}
        for label, event in zip(labels, items):
            queue = positions[key(event)]
            require(queue, "调用混入未知或多余输入")
            i = queue.popleft()
            require(accepted[i] <= start and payload[label] == original(events, i, aliases),
                    f"{scene} 行 {i} 的请求原文、背景、版本或时序不符")
            require(votes[label] in ("是", "否"), "投票不明")
            group.append(i)
            limit = targets.get(i, {}).get("until")
            traces[i] = dict(i=i, event=event, call=j, item=label, batch_size=len(items),
                             request=identifier, accepted_ns=accepted[i], start_ns=start, end_ns=end,
                             vote=votes[label], target=i in targets, until_ms=limit,
                             expired_at_return=limit is not None and end >= limit * MS)
        groups.append(tuple(group))
    require(len(chat) == 1 and all(not q for q in positions.values()), "漏送事件或问题")
    runtime = Counter((c["kind"], c["ready"], c["items"], c["bytes"], tuple(c["usage"]))
                      for c in data["runtime"]["calls"] if c["finish_reason"] == "stop")
    require(counters == runtime and len(calls) == len(data["runtime"]["calls"]), "运行时调用账不一致")
    planned = []
    for i in background:
        if (not planned or method == "raw" or len(planned[-1]) >= 12
                or events[i]["at"] >= events[planned[-1][0]]["at"] + 400):
            planned.append([])
        planned[-1].append(i)
    require(sorted(groups) == sorted(map(tuple, planned)), "与 400 毫秒、12 条上限的分组不同")
    # 仅核目标事实是否出现在提醒行。答复和群预览不替代提醒，不在此判正式时效。
    matched, extra = {}, []
    for push in pushes:
        text = push["text"]
        candidates = [i for i, g in targets.items() if i < push["prefix"] and
                      all(any(w in text for w in synonyms) for synonyms in g["need"])]
        if not candidates:
            extra.append(push)
            continue
        require(len(candidates) == 1 and candidates[0] not in matched, "提醒对应不唯一")
        i = candidates[0]
        require(traces[i]["vote"] == "是" and traces[i]["end_ns"] <= push["done_ns"],
                "与所选项投票或写完时间矛盾")
        if events[i]["source"] == "inbox":
            require(text == events[i]["value"], "来信提醒与原件不同")
        matched[i] = push
        traces[i]["push"] = push
    counts = dict(background=len(background), event_calls=len(groups), chat_calls=len(chat), total_tokens=usage,
                  positive=sum(t["vote"] == "是" for t in traces.values()), targets=len(targets),
                  target_yes=sum(traces[i]["vote"] == "是" for i in targets),
                  target_expired=sum(traces[i]["expired_at_return"] for i in targets),
                  target_shown=len(matched), extra=len(extra))
    return dict(n=row["n"], method=method, scene=scene, counts=counts,
                items=[traces[i] for i in background], extra=extra)


def read_session(folder):
    folder = Path(folder).resolve()
    # 文件名和清单均已固定。封存未完成时，不读其他记录。
    require(folder.name in PINS and (folder / "seal.json").is_file(), "请选择已封存的 s1 或 s2")
    pin = PINS[folder.name]
    seal = json.loads(checked(folder / "seal.json", pin))
    files = {name: checked(folder / name, digest) for name, digest in seal.items()}
    lock = json.loads(files["lock.json"])
    trials, monitor = rows(files["trials.jsonl"]), rows(files["monitor.jsonl"])
    require(len(trials) == len(lock["order"]) == 16 and lock["batch_limit"] == 12
            and lock["window_ms"] == 400 and monitor[0]["lock"] == seal["lock.json"], "封存配置不符")
    root = folder.parent.parent
    prompts, results, totals = {}, [], defaultdict(Counter)
    calls, tokens = 1, sum(monitor[1]["reply"]["usage"])
    for n, row in enumerate(trials):
        spec, data = row["spec"], row["data"]
        require(row["n"] == n and spec == lock["order"][n], "场次顺序异常")
        calls += len(data["attempts"])
        tokens += sum(sum(a["reply"]["usage"]) for a in data["attempts"])
        require(monitor[n+3]["after"] == calls, "外层调用计数不一致")
        if spec["method"] not in ("raw", "raw_batch"):
            continue
        path = "examples/" + spec["scene"]
        inputs = checked(root / (path+".jsonl"), spec["sha256"])
        require(spec["sha256"] == lock["files"][path+".jsonl"], "输入清单不符")
        goals = json.loads(checked(root / (path+".goals.json"), lock["files"][path+".goals.json"]))
        item = inspect(row, rows(inputs), goals, files[f"terminal-{n:02d}.txt"], prompts)
        totals[spec["method"]].update(item["counts"])
        results.append(item)
    require(all(r["attempts"] == calls and r["tokens"] == tokens for r in monitor[-2:]), "总量不一致")
    require(len(results) == 8, "原始两路缺场次")
    settings = {k: lock[k] for k in ("wheel", "model", "weights", "temperature", "slots", "context", "output_limit")}
    return dict(seal=pin, settings=settings, totals=totals, results=results, prompts=prompts)


def compare(left, right):
    require(left["settings"]["slots"] != right["settings"]["slots"], "需要两档不同记录")
    def index(d):
        return {(r["method"], r["scene"], x["i"]): x for r in d["results"] for x in r["items"]}
    a, b = index(left), index(right)
    require(a.keys() == b.keys() and all((a[k]["request"], a[k]["item"], a[k]["event"]) ==
            (b[k]["request"], b[k]["item"], b[k]["event"]) for k in a), "两档模型消息、输入或结构不同")
    counts, distinct = Counter(), set()
    for pool in (a, b):
        for (method, _, _), x in pool.items():
            if x["target"] and x["event"]["source"] == "inbox":
                distinct.add(x["event"]["value"])
                group = method if method == "raw" else ("batch_alone" if x["batch_size"] == 1 else "batch_joint")
                counts[group + "_" + x["vote"]] += 1
    return dict(same_request_items=len(a), different_votes=[k for k in a if a[k]["vote"] != b[k]["vote"]],
                distinct_target_letters=len(distinct), target_letter_votes=counts)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--compare", type=Path, help="另查一档，按原始输入位置核对请求和投票")
    args = parser.parse_args()
    report = read_session(args.folder)
    if args.out:
        with args.out.open("x", encoding="utf-8") as output:
            json.dump(report, output, ensure_ascii=False, indent=2)
    print(json.dumps(report["totals"], ensure_ascii=False))
    if args.compare:
        other = read_session(args.compare)
        print(json.dumps(other["totals"], ensure_ascii=False))
        print(json.dumps(compare(report, other), ensure_ascii=False))
