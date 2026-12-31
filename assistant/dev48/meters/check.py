"""设备协议离线回归。设置按事先指定的原文核对，不能据此裁决自然语言质量。"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("同一个对象有重复字段")
    return result


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def load(path):
    data = path.read_bytes()
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    return obj, hashlib.sha256(data).hexdigest()


def natural(v):
    return type(v) is int and v >= 0


def fact_key(fact):
    if fact is not None:
        require(type(fact) is list and len(fact) == 3 and natural(fact[0])
                and natural(fact[1]) and type(fact[2]) is str and fact[2], "读数格式错误")
        return tuple(fact)
    return None


def plan(case, rows, name=""):
    """Control windows are keyed by the original 1-based input row, not by time."""
    events, end = case["events"], case["end_ms"]
    readings, controls = [], {}
    for lo, hi, kind, key, fact in rows:
        require(natural(lo) and natural(hi) and lo <= hi <= end, name + " 预期窗口错误")
        if kind == "control":
            require(natural(key) and 1 <= key <= len(events) and key not in controls
                    and events[key - 1][1] in ("ask", "set") and events[key - 1][0] <= lo
                    and type(fact) is str and fact.strip(), name + " 设置预期缺原文、重复或来源行错误")
            controls[key] = (lo, hi, fact)
        else:
            require(kind in ("answer", "push") and (not readings or readings[-1][1] < lo),
                    name + " 预期窗口错误")
            readings.append((lo, hi, kind, key, fact))
    # Old sets promised no specific wording or intermediate deadline.
    for i, event in enumerate(events, 1):
        if event[1] == "set":
            controls.setdefault(i, (event[0], end, None))
    questions = [i for i, e in enumerate(events, 1) if e[1] == "ask" and i not in controls]
    answers = [row for row in readings if row[2] == "answer"]
    require(len(questions) == len(answers), name + " 有问题缺预期或多余答复")
    require(all(events[i - 1][0] <= a[1] for i, a in zip(questions, answers)), name + " 答复早于提问")
    return readings, controls, questions


def validate(suite, wanted):
    require(suite["format"] == "device-sample/1" and suite["cases"].keys() == wanted.keys(),
            "输入和预期场名不一致")
    for name, case in suite["cases"].items():
        events, end = case["events"], case["end_ms"]
        require(events and natural(end) and all(natural(e[0]) and e[0] <= end for e in events)
                and [e[0] for e in events] == sorted(e[0] for e in events), name + " 事件顺序错误")
        readings, _, _ = plan(case, wanted[name], name)
        for lo, hi, kind, key, fact in readings:
            if fact_key(fact) is not None:
                stamp, value, unit = fact
                binding = suite["bindings"][key]
                require(unit == binding["unit"] and stamp <= lo <= hi < stamp + binding["ttl_ms"]
                        and any(e[1] == "sample" and e[2] == key and e[5:] == [stamp, value]
                                and e[0] <= lo for e in events), name + " 预期需要可追溯的新鲜原件")


def index_rows(rows, channel):
    require(type(rows) is list, channel + " 应为列表")
    result = {}
    previous = -1
    for row in rows:
        require(type(row) is list and len(row) == 6, channel + " 需六列")
        rid, at, kind, key, fact, text = row
        require(type(rid) is str and rid and rid not in result, channel + " 写出编号为空或重复")
        require(natural(at) and at >= previous, channel + " 时间无效或回退")
        require(type(kind) is str and kind and type(key) is str and key
                and type(text) is str and text.strip(), channel + " 缺少类别、设备或实文")
        result[rid] = (at, kind, key, fact_key(fact), text)
        previous = at
    return result


def origins(events, controls, questions, run, problems):
    # offers also contains rejected rows. Only queued rows advance the admission count.
    offers, admitted = run["offers"], run["admitted"]
    require(type(offers) is list and type(admitted) is list, "缺原始入口列表")
    if len(offers) != len(events):
        problems.append("入口记录与输入行数不符")
    count, positions = 0, {}
    for i, (event, offer) in enumerate(zip(events, offers), 1):
        original, status, position = offer
        require(original == event, f"第 {i} 行入口原文不符")
        if status != "queued":
            if i in controls or i in questions:
                problems.append(f"第 {i} 行本人操作未接收")
            continue
        count += 1
        require(natural(position) and position == count <= len(admitted), "进线序号错误")
        if i not in controls and i not in questions:
            continue
        source = admitted[count - 1]
        require(type(source) is dict, "入口来源格式错误")
        if (source.get("source") != ("control" if i in controls else "chat")
                or source.get("key") != "manual" or not natural(source.get("seq")) or source["seq"] != i
                or not natural(source.get("issued")) or source["issued"] != event[0]
                or not natural(source.get("at")) or source["at"] < event[0]):
            problems.append(f"第 {i} 行来源不符")
        else:
            positions[i] = count
    require(count == len(admitted), "入口与消费数量不符")
    return positions


def visible(key, fact, text, bindings):
    """Check visible values independently of the supplied six-column annotation."""
    if bindings is None:
        if fact is None:
            return text.endswith("，当前读数未知。")
        stamp, value, unit = fact
        return text.endswith(f"为{value}{unit}，采样于 {stamp} ms。")
    spec = bindings.get(key, {})
    name = spec.get("name", key)
    if fact is None:
        return text == name + "，当前读数未知。"
    stamp, value, unit = fact
    prefix = name + "，" + spec.get("field", "")
    return any(text == f"{prefix}{verb}{value}{unit}，采样于 {stamp} ms。"
               for verb in ("为", "偏低，当前为"))


def raw_rows(rows, label):
    require(type(rows) is list, label + " 原始记录须为列表")
    previous, writes = -1, {}
    for rid, at, note in rows:
        require(type(rid) is str and rid and rid not in writes and natural(at) and at >= previous
                and type(note) is dict and natural(note.get("at")) and natural(note.get("admitted"))
                and type(note.get("kind")) is str and type(note.get("text")) is str and note["text"].strip(),
                label + " 原始记录格式、顺序或写出编号错误")
        writes[rid] = (at, note)
        previous = at
    return writes


def check_raw(case, expected, controls, questions, run, sent, received, bindings, problems):
    explicit = sum(text is not None for _, _, text in controls.values())
    result = {"预期": len(controls), "指定原文": explicit, "发出": 0, "实收": 0, "核实": 0}
    fields = {"offers", "admitted", "attempts", "receipts"}
    if not fields <= run.keys():
        if controls or fields & run.keys():
            problems.append("缺入口或原始收发记录，无法核实本人操作")
        result["记录"] = "缺原始记录"
        return result, None

    positions = origins(case["events"], controls, questions, run, problems)
    by_position = {positions[i]: i for i in controls if i in positions}
    answers = list(zip(questions, (r for r in expected if r[2] == "answer")))
    attempts = raw_rows(run["attempts"], "发出")
    receipts = raw_rows(run["receipts"], "实收")
    paired = set()
    for rid in attempts.keys() | receipts.keys():
        if rid not in receipts:
            problems.append(rid + " 原始发出后无实收")
        elif rid not in attempts:
            problems.append(rid + " 原始实收缺发出记录")
        elif attempts[rid][0] > receipts[rid][0] or attempts[rid][1] != receipts[rid][1]:
            problems.append(rid + " 原始两侧时间倒置或内容不同")
        else:
            paired.add(rid)

    matched, checked = [], {}
    for label, raw, entries in (("发出", attempts, sent), ("实收", receipts, received)):
        checked[label] = set()
        verified, seen, projection = {}, set(), set()
        for rid, (at, note) in raw.items():
            kind, pos, text = note["kind"], note["admitted"], note["text"]
            why = f"{label} {rid} "
            if note["at"] > at or (run["through_ms"] is not None and at > run["through_ms"]):
                problems.append(why + "原始时刻倒置或超出观察终点")
            if kind == "chat":
                continue  # A question echo never satisfies an answer or a setting.
            if kind == "control":
                result[label] += 1
                i = by_position.get(pos)
                if i is None:
                    problems.append(why + "设置来源不符或设置提示冒充普通回答")
                    continue
                lo, hi, wanted = controls[i]
                if i in seen:
                    problems.append(why + f"第 {i} 行重复设置回执")
                    verified.pop(i, None)
                elif at > hi:
                    problems.append(why + f"第 {i} 行设置回执晚到 {at} ms，截止 {hi} ms")
                elif at < lo or note["at"] < run["admitted"][pos - 1]["at"] or note["at"] > at:
                    problems.append(why + f"第 {i} 行设置回执过早或时间倒置")
                elif wanted is not None and text != wanted:
                    problems.append(why + f"第 {i} 行设置回执答非所问，原文不符")
                else:
                    verified[i] = rid
                seen.add(i)
                continue
            projection.add(rid)
            if rid not in entries or (at, kind, text) != (*entries[rid][:2], entries[rid][-1]):
                problems.append(why + "原文、类别或时刻与读数表不符")
                continue
            _, _, key, fact, _ = entries[rid]
            if not visible(key, fact, text, bindings):
                problems.append(why + "答非所问，设置提示或其他原文不能充当设备读数")
                continue
            if kind == "answer":
                # An intervening sample may advance the answer's watermark after the echo.
                q = next((q for q, row in answers if row[0] <= at <= row[1]), None)
                source = run["admitted"][pos - 1] if 1 <= pos <= len(run["admitted"]) else None
                if q is not None and (q not in positions or pos < positions[q] or type(source) is not dict
                                      or not natural(source.get("at")) or source["at"] > note["at"]):
                    problems.append(why + f"第 {q} 行答复来源不符")
                    continue
            checked[label].add(rid)
        for i in controls.keys() - seen:
            if label == "发出":
                problems.append(f"第 {i} 行漏设置，未发设置回执")
            elif i in matched[0]:
                problems.append(f"第 {i} 行已发设置回执但无实收")
        if projection != entries.keys():
            problems.append(label + " 原始记录与读数表编号不符")
        matched.append(verified)
    result["核实"] = sum(rid in paired and matched[1].get(i) == rid for i, rid in matched[0].items())
    return result, checked


def compare_case(case, expected, run, bindings=None):
    expected, controls, questions = plan(case, expected)
    attempts, end, error = run["attempted"], run["through_ms"], run["error"]
    require(natural(attempts) and (end is None or natural(end))
            and (error is None or type(error) is str and error), "尝试数、完成时刻或错误格式不对")
    sent = index_rows(run["sent"], "发出")
    received = index_rows(run["received"], "实收")
    problems = []
    complete = attempts == len(case["events"]) and end is not None and end >= case["end_ms"] and not error
    if not complete:
        problems.append("未跑完或有接入错误")
    if end is not None and any(r[0] > end for r in [*sent.values(), *received.values()]):
        problems.append("记录超出观察终点")
    for rid in sent.keys() - received.keys():
        problems.append(rid + " 发出后无实收")
    for rid, receipt in received.items():
        if rid not in sent:
            problems.append(rid + " 实收缺发出记录")
        elif receipt[0] < sent[rid][0] or receipt[1:] != sent[rid][1:]:
            problems.append(rid + " 两侧时间倒置或内容不同")

    settings, checked = check_raw(case, expected, controls, questions, run, sent, received, bindings, problems)
    # 每个窗口只允许一条。发出与实收分开逐条匹配，保留多发和漏发并存的情况。
    counts = {}
    for label, entries in (("发出", sent), ("实收", received)):
        matched = set()
        for rid, (at, kind, key, fact, _) in entries.items():
            if checked is not None and rid not in checked[label]:
                continue
            match = next((i for i, (lo, hi, k, d, f) in enumerate(expected)
                          if lo <= at <= hi and (kind, key, fact) == (k, d, fact_key(f))), None)
            if match is None or match in matched:
                reason = "多出、过早或事实不符"
                if any(lo <= at <= hi and k == "answer" and (kind, key, fact) != (k, d, fact_key(f))
                       for lo, hi, k, d, f in expected):
                    reason = "答非所问"
                elif any(at > hi and (kind, key, fact) == (k, d, fact_key(f)) for _, hi, k, d, f in expected):
                    reason = "晚到或重复"
                problems.append(f"{label} {rid} 第 {at} ms {reason}")
            else:
                matched.add(match)
        counts[label] = {"条数": len(entries), "吻合": len(matched)}
        if len(matched) < len(expected):
            missing = [f"{w[0]}ms/{w[2]}/{w[3]}" for i, w in enumerate(expected) if i not in matched]
            problems.append(label + " 未证实 " + ", ".join(missing))
    return {"完整":complete, "符合": not problems, "预期":len(expected), **counts,
            "设置":settings, "差异":sorted(problems)}


def compare(suite, digest, expected, evidence):
    validate(suite, expected)
    require(evidence["input_sha256"] == digest, "输入摘要不一致，不能拼接不同批次")
    require(type(evidence["candidate"]) is str and evidence["candidate"].strip(), "缺候选版本")
    runs = evidence["runs"]
    require(type(runs) is dict and runs.keys() <= suite["cases"].keys(), "多出未知场名")
    reports = {name: compare_case(suite["cases"][name], expected[name], run, suite["bindings"])
               for name, run in runs.items()}
    return {"候选":evidence["candidate"], "计划场数":len(expected), "有记录":len(runs),
            "完整":sum(r["完整"] for r in reports.values()),
            "符合":sum(r["符合"] for r in reports.values()),
            "无记录":sorted(expected.keys() - reports.keys()), "逐场":reports}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=HERE, help="输入与预期所在目录，默认本文件所在目录")
    parser.add_argument("--expected", type=Path, help="单独指定预期副本，保留原文件")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--input", action="store_true", help="只打印带摘要的合成输入，不加载预期")
    mode.add_argument("--compare", type=Path, help="比较本机采集的 JSON")
    args = parser.parse_args()
    suite, digest = load(args.data / "inputs.json")
    if args.input:
        print(json.dumps({"input_sha256":digest, **suite}, ensure_ascii=False))
        return 0
    expected, _ = load(args.expected or args.data / "expected.json")
    validate(suite, expected)
    if args.compare is None:
        print("仅校验输入与预期，未运行任何候选。")
        plans = [plan(c, expected[n]) for n, c in suite["cases"].items()]
        print(len(expected), "场", sum(len(c["events"]) for c in suite["cases"].values()),
              "行", sum(len(p[0]) for p in plans), "项读数与提醒", sum(len(p[1]) for p in plans), "项设置", digest)
        return 0
    evidence, _ = load(args.compare)
    report = compare(suite, digest, expected, evidence)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(report["符合"] != report["计划场数"])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError) as exc:
        print("无法判读", exc, file=sys.stderr)
        sys.exit(2)
