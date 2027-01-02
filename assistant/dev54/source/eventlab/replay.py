"""Validate and reproduce a trusted local capture with its original input boundaries.

No classifier, network, external commands, user account or model runs here.
The capture contains the unredacted synthetic inputs. Keep it local.
"""
import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

from .domain import Event
from .early import check_row
from .level_intent import bound_input
from .mailboxes import (_Assigned, _Copy, _DeviceAlert, _Direct, _LookupAssignment,
                        _LookupUrgent, _Ordinary, _Urgent,
                        _Waiting, _Unresolved, _Unverified, _WatchAlert, _Withheld)
from .model import _unique_fields
from .owner import _OwnerLookup, _WorkTurn, _line, once_term
from .schedule import Observed, Playback, require
from .session import Session
from .sources import MAX_EVENTS, MAX_LINE_BYTES, _lane, load_replay
from .devices import DeviceEvent, MeterSession, MeterSpec, _Watch, _WATCH
from .processes import ProofEvent, _RecordedProof


FORMAT = "eventlab.local/4"
TYPED = "eventlab.local/5"
METERS = "eventlab.local/6"
PROCESSES = "eventlab.local/7"
VERSION = "0.4.0.dev54"


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf8")


def digest(value):
    return sha256(canonical(value)).hexdigest()


def input_bytes(events):
    return b"".join(canonical(asdict(e)) + b"\n" for e in events)


def _recipient_input(info, rows):
    # Preserve the original input binding unless the host opted in.
    parts = [info["events"], rows]
    if info.get("urgent_on_ready"):
        parts.append("urgent_on_ready")
    if info.get("group_resume"):
        parts.append("group_resume")
    return digest(parts)


def snapshot(session, *, detail=None):
    """After a complete run. Only synthetic, zero-provider-call input is supported."""
    schedule = session.schedule
    status = session.confirmation_status()
    require(not status["pending"] and not status["failed"], "有未确认的写出")
    require(type(schedule) is Observed and not schedule.overflow, "未启用实时采集或超过步骤上限")
    stats = session.source.status()
    require(stats["complete"] and stats["consumed"] == len(session.events) == session.admitted,
            "实时输入没有全部收完")
    require(not session.out["calls"] and not session.out["invalid"] and not session.out["dropped"],
            "仅支持未调用模型且交付完整的本地场次")
    metered = isinstance(session, MeterSession)
    types = {"process": ProofEvent}
    if metered:
        types["device"] = DeviceEvent
    events = [types.get(row["source"], Event)(**row) for row in session.events]
    require(0 < len(events) <= MAX_EVENTS and events[-1].at <= 60_000, "超出文件回放范围")
    require(detail is None or type(detail) is dict, "来源说明应为 JSON 对象")
    info = dict(format=FORMAT, install=VERSION, method=session.out["method"], slots=session.slots,
                track_mail=session.state.changes is not None,
                mail_checks=session._mail_checks,
                allow_once=session.state.allow_once, owner_reads=list(session._once_rows),
                context=None if detail is None else digest(detail),
                window=session.window, events=sha256(input_bytes(events)).hexdigest(),
                summary=session.summary(), terminal=session.writes, schedule=schedule.steps)
    if session._recipient_rows:
        # Keep the ordinary JSONL schema unchanged. Bind each trusted decision
        # to its admitted position, including unaddressed and fully silent rows.
        rows = [x[:] for x in session._recipient_rows]
        if session.urgent_on_ready:
            info["urgent_on_ready"] = True
        if session.group_resume:
            info["group_resume"] = True
        info.update(format=TYPED, recipients=rows,
                    recipient_input=_recipient_input(info, rows))
    if metered:
        settings = dict(specs={k: asdict(spec) for k, spec in session._specs.items()},
                        merge_ms=session._merge, owner_controls=list(session._watch_rows))
        if session._urgent_low:
            settings["urgent_low"] = sorted(session._urgent_low)
        if session._warning_choices:
            settings["warning_choices"] = True
        if session._warning_scope.record:
            settings["warning_policy"] = [row[:] for row in session._warning_scope.record]
        if session._warnings.ranges:
            settings.update(warning_ranges={k:list(v) for k,v in session._warnings.ranges.items()},
                            warning_checks=session._warnings.checks)
        info.update(format=METERS, meters=settings,
                    meter_input=digest([info["events"], settings, info.get("recipient_input")]),
                    device_status=[row[:] for row in session._device_status])
    if session.state.proofs.status:
        info.update(format=PROCESSES, process_status=[row[:] for row in session.state.proofs.status])
    if session.work is not None:
        info["work_turns"] = list(session.work.rows)
        info["work_input"] = digest([info["events"], info["work_turns"], info.get("recipient_input")])
    if session.preview_topics:
        info["preview_topics"] = list(session.preview_topics)
        info["preview_input"] = digest([info["events"], info["preview_topics"]])
    if session.on_chat_limit == "report":
        info["on_chat_limit"] = "report"
    verify(events, info, detail=detail)
    return events, info


def _isolated_events(events, enabled, indices):
    """Recreate foreground provenance only inside the in-memory audit receiver.

    events.jsonl remains a plain input script. The sidecar describes a prior
    capture; it cannot grant access to a live inbox or trigger any delivery.
    """
    require(type(enabled) is bool and type(indices) is list and len(indices) <= len(events)
            and (enabled or not indices), "一次查阅选项")
    rows = list(events)
    require(all(type(e) in (Event, DeviceEvent, ProofEvent) for e in rows), "输入记录类型")
    rows = [_RecordedProof(**asdict(e)) if type(e) is ProofEvent else e for e in rows]
    keys, previous = set(), 0
    for n in indices:
        require(type(n) is int and previous < n <= len(rows), "本人查阅位置")
        e = rows[n-1]
        require(e.source == "chat" and e.key != "prefs" and once_term(e.value) is not None,
                "本人查阅条目")
        keys.add(e.key)
        rows[n-1] = _OwnerLookup(**asdict(e))
        previous = n
    last = {}
    for e in rows:
        if e.source in {"control", "chat"} and e.key in keys:
            require(e.seq > last.get(e.key, 0), "本人输入次序")
            last[e.key] = e.seq
    return rows


def _isolated_deliveries(events, info):
    rows = _isolated_events(events, info["allow_once"], info["owner_reads"])
    if "work_turns" in info:
        positions = info["work_turns"]
        require(type(positions) is list and len(positions) <= len(rows)
                and info["work_input"] == digest([info["events"], positions, info.get("recipient_input")]),
                "事项输入不符")
        keys, previous = set(), 0
        for i in positions:
            require(type(i) is int and previous < i <= len(rows), "事项指令位置")
            e = rows[i-1]
            require(type(e) is Event and e.source == "chat" and e.key != "prefs"
                    and _line(e.value) == e.value, "本人事项入口")
            rows[i-1] = _WorkTurn(**asdict(e))
            keys.add(e.key)
            previous = i
        last = {}
        for e in rows:
            if e.source in {"chat", "control"} and e.key in keys:
                require(e.seq > last.get(e.key, 0), "事项次序")
                last[e.key] = e.seq
    if "recipients" not in info:
        return rows
    recipients = info["recipients"]
    positions = [i for i,e in enumerate(rows,1) if e.source == "inbox"]
    require(type(recipients) is list and len(recipients) == len(positions) > 0
            and type(info["mail_checks"]) is list, "收件范围和来源核验")
    for expected, item in zip(positions, recipients):
        require(type(item) is list and len(item) in (2, 3, 4) and type(item[0]) is int
                and item[0] == expected and type(item[1]) is bool, "收件范围与来信位置")
        meta = {}
        if type(item[-1]) is dict:
            ref = item[-1]
            item = item[:-1]
            require(len(item) in (2, 3) and set(ref) == {"delivered"}
                    and type(ref["delivered"]) is int and 0 <= ref["delivered"] < rows[expected-1].seq
                    and ((item[1] and len(item) == 3
                          and item[2] in ("assigned", "urgent", "lookup", "urgent_lookup", "copy"))
                         or (not item[1] and rows[expected-1].value == "当前无可投递任务")),
                    "任务与已送达指令的对应关系")
            require(not ref["delivered"] or len(item) == 3 and
                    item[2] in ("assigned", "urgent", "lookup", "urgent_lookup", "withheld"),
                    "已结束或未核实的事项不能沿用旧指令")
            meta["obligation"] = ref["delivered"]
        if len(item) == 4:
            require(type(item[3]) is int and 0 < item[3] < rows[expected-1].seq and
                    ((item[1] and item[2] in ("assigned","urgent","lookup","urgent_lookup"))
                     or (not item[1] and item[2] in ("restricted", "withheld")
                         and rows[expected-1].value == "当前无可投递任务")), "权限变化须绑定既有事项")
            meta["access_since"] = item[3]
        if len(item) == 4 and not item[1] and item[2] == "restricted":
            cls = _Ordinary
        elif len(item) >= 3:
            require((item[1] and item[2] in ("assigned", "urgent", "copy", "alert", "device_alert",
                                           "lookup", "urgent_lookup")) or
                    (not item[1] and item[2] in ("waiting", "unresolved", "unverified", "withheld")), "任务指派须有本人直送依据")
            if item[2] in ("unverified", "withheld"):
                require(rows[expected-1].value == "当前无可投递任务", "暂不可核实的任务不能携带正文")
            cls = {"copy": _Copy, "assigned": _Assigned, "urgent": _Urgent, "alert": _WatchAlert,
                   "lookup": _LookupAssignment, "urgent_lookup": _LookupUrgent,
                   "device_alert": _DeviceAlert, "waiting": _Waiting,
                   "unresolved": _Unresolved, "unverified": _Unverified, "withheld": _Withheld}[item[2]]
        else:
            cls = _Direct if item[1] else _Ordinary
        rows[expected-1] = cls(**asdict(rows[expected-1]), **meta)
    require(info["recipient_input"] == _recipient_input(info, recipients), "收件说明与输入不符")
    return rows


def _replay_gate(checks, ranges, size):
    """Recreate only the host's decision for the recorded operation."""
    if checks is None:
        return None
    require(type(checks) is list and len(checks) <= 2 * size, "预警核验长度")
    for row in checks:
        require(type(row) is list and len(row) == 6 and type(row[0]) is str and row[0] in ranges
                and row[1] in ("set", "show", "push") and type(row[-1]) is bool
                and (type(row[2]) is int or row[1] == "show" and row[2] is None)
                and (all(type(v) is int and v > 0 for v in row[3:5]) if row[1] == "push"
                     else row[3:5] == [None, None]), "预警核验内容")
    responses = iter(checks)

    def gate(alias, operation, limit, reading):
        row = next(responses, None)
        return row is not None and row[:-1] == check_row(alias, operation, limit, reading) and row[-1]

    return gate


def _warning_history(header, specs):
    """Validate external grant observations, never saved accept/reject decisions."""
    if "warning_policy" not in header:
        return {}
    positions = set(header["owner_controls"])
    history = header["warning_policy"]
    require("warning_ranges" in header and type(history) is list
            and 0 < len(history) <= len(positions), "预警授权记录")
    observed, latest, previous = {}, {}, 0
    for row in history:
        require(type(row) is list and len(row) == 5, "预警授权字段")
        n, key, posted, changed, enabled = row
        require(type(n) is int and n > previous and n in positions
                and (key is None or type(key) is str and key in specs)
                and all(type(v) is int and 0 <= v < 2**63 for v in (posted, changed))
                and (posted or changed) and type(enabled) is bool
                and (key in header["warning_ranges"] if changed else enabled), "预警授权信息")
        old = latest.get(key, (0, True))
        require(changed > old[0] or (changed, enabled) == old, "预警授权次序")
        observed[n] = posted
        latest[key] = changed, enabled
        previous = n
    return observed


def _isolated_meters(rows, info):
    """Validate raw accepted offers and reconstruct control tags in isolation.

    The recorded dispositions are outputs. Never feed them to the state machine.
    """
    header = info["meters"]
    fields = {"specs", "merge_ms", "owner_controls"}
    require(type(header) is dict
            and set(header) - {"urgent_low", "warning_choices", "warning_policy"}
            in (fields, fields | {"warning_ranges", "warning_checks"})
            and type(header["specs"]) is dict and 0 < len(header["specs"]) <= 256
            and type(header["owner_controls"]) is list, "设备配置")
    require(info["meter_input"] == digest([info["events"], header, info.get("recipient_input")]),
            "设备输入与登记信息不符")
    specs = {}
    for k, spec in header["specs"].items():
        require(type(spec) is dict and set(spec) == {"name","field","unit","maximum","low","ttl_ms"},
                "设备量定义")
        specs[k] = MeterSpec(**spec)
    keys, previous = set(), 0
    for n in header["owner_controls"]:
        require(type(n) is int and previous < n <= len(rows), "设备关注指令位置")
        e = rows[n-1]
        require(type(e) is Event and e.key != "prefs" and e.source == "control"
                and (_WATCH.fullmatch(e.value) or bound_input(e.value, specs)), "无法识别本人的设备指令")
        rows[n-1] = _Watch(**asdict(e))
        keys.add(e.key)
        previous = n
    opened, last = set(), {}
    for e in rows:
        if type(e) is DeviceEvent:
            handle = (e.key, e.generation)
            require(e.key in specs, "未登记的设备代号")
            if e.operation == "open":
                require(handle not in opened, "同一设备连接重复打开")
                opened.add(handle)
            else:
                require(handle in opened, "先打开设备再提交")
                if e.operation == "sample":
                    require(e.value <= specs[e.key].maximum, "读数超出设备量程")
        elif e.source in ("control", "chat") and e.key in keys:
            require(e.seq > last.get(e.key, 0), "本人设备输入次序")
            last[e.key] = e.seq
    opts = dict(specs=specs, merge_ms=header["merge_ms"])
    if "urgent_low" in header:
        urgent = header["urgent_low"]
        require(type(urgent) is list and 0 < len(urgent) <= len(specs)
                and all(type(k) is str and k in specs for k in urgent)
                and urgent == sorted(set(urgent)), "即时低值告警设备")
        opts["urgent_low"] = urgent
    if "warning_ranges" in header:
        ranges = header["warning_ranges"]
        require(type(ranges) is dict and 0 < len(ranges) <= len(specs) and
                all(type(v) is list and len(v) == 2 for v in ranges.values()), "登记预警范围")
        opts.update(warning_ranges=ranges, warning_gate=_replay_gate(header["warning_checks"], ranges, len(rows)))
    if "warning_choices" in header:
        require("warning_ranges" in header and header["warning_choices"] is True, "个人预警补充选项")
        opts["warning_choices"] = True
    for n, stamp in _warning_history(header, specs).items():
        rows[n-1] = _Watch(**asdict(rows[n-1]), stamp=stamp)
    return opts


def _recorded_checks(rows, size, *, work=False):
    """Reproduce observations in isolation. No live host or access grant."""
    if rows is None:
        return None
    require(type(rows) is list and len(rows) <= (12 if work else 3) * size, "查源记录长度")
    for row in rows:
        require(type(row) is list and len(row) == 4 and type(row[0]) is str
                and type(row[1]) is int and row[1] >= 1
                and (row[2] in ("read", "push", "invalidate") or work and row[2] in ("waiting", "retire"))
                and type(row[3]) is bool,
                "查源记录字段")
    decisions = iter(rows)

    def replay(key, seq, purpose):
        row = next(decisions, None)
        return row is not None and row[:3] == [key, seq, purpose] and row[3]

    return replay


def verify(events, info, *, detail=None):
    """Recompute visible output before consulting expected words or counters."""
    require(type(info) is dict and info.get("format") in (FORMAT, TYPED, METERS, PROCESSES) and
            info.get("install") == VERSION, "版本")
    processes = info["format"] == PROCESSES
    metered = info["format"] == METERS or (processes and "meters" in info)
    typed = info["format"] == TYPED or ((metered or processes) and "recipients" in info)
    extra = {"recipients", "recipient_input"} if typed else set()
    if "urgent_on_ready" in info:
        require(typed and info["urgent_on_ready"] is True, "急件调度选项")
        extra.add("urgent_on_ready")
    if "group_resume" in info:
        require(typed and info["group_resume"] is True and "work_turns" in info, "成组更正选项")
        extra.add("group_resume")
    require(processes == any(type(e) is ProofEvent for e in events), "校验进程与记录版本不符")
    if processes:
        extra.add("process_status")
    work = "work_turns" in info
    if work:
        extra.update(("work_turns", "work_input"))
        require(info.get("track_mail") is True and type(info.get("mail_checks")) is list, "事项须逐笔查源")
    if "preview_topics" in info:
        require(type(info["preview_topics"]) is list and 1 <= len(info["preview_topics"]) <= 128
                and info.get("preview_input") == digest([info["events"], info["preview_topics"]]),
                "群聊预览公开主题")
        extra.update(("preview_topics", "preview_input"))
    if "on_chat_limit" in info:
        require(info["on_chat_limit"] == "report", "普通问答限额处置")
        extra.add("on_chat_limit")
    if metered:
        extra.update(("meters", "meter_input", "device_status"))
    else:
        require(all(type(e) in (Event, ProofEvent) for e in events), "普通记录不能提供设备")
    require(set(info) == extra | {"format","install","method","slots","window",
            "events","summary","terminal","schedule","context","track_mail","allow_once","owner_reads","mail_checks"}, "记录字段")
    require(type(info["track_mail"]) is bool, "来信更正选项")

    require((detail is None and info["context"] is None) or
            (type(detail) is dict and info["context"] == digest(detail)), "采集来源说明不一致")
    require(type(info["window"]) is int and 1 <= info["window"] <= 60_000, "合并窗口")
    require(type(info["slots"]) is int and info["slots"] in (1,2)
            and info["method"] in ("rule_first","focus"), "方法或并发")
    require(0 < len(events) <= MAX_EVENTS and events[-1].at <= 60_000, "输入数量或时间")
    require(sha256(input_bytes(events)).hexdigest() == info["events"], "输入与采集时不同")
    # These are the accepted live inputs, including duplicates and conflicts.
    # They have to exercise the very same live adjudication path in order.
    inputs = _isolated_deliveries(events, info)
    options = _isolated_meters(inputs, info) if metered else {}
    clock = Playback(inputs, info["schedule"])
    # The replay never sends a real notification. Count the recomputed writes
    # in a separate receiver instead of showing data from an unverified file.
    delivered = []

    def receive(message):
        delivered.append(asdict(message))
        return True

    engine_type = MeterSession if metered else Session
    engine = engine_type(clock, method=info["method"], slots=info["slots"], window=info["window"],
                         receiver=receive, capture=True, track_mail=info["track_mail"],
                         urgent_on_ready=info.get("urgent_on_ready", False),
                         group_resume=info.get("group_resume", False),
                         preview_topics=info.get("preview_topics", ()),
                         on_chat_limit=info.get("on_chat_limit", "raise"),
                         allow_once=info["allow_once"], work="local" if work else None,
                         check_mail=_recorded_checks(info["mail_checks"], len(events), work=work),
                         **options)
    if metered:
        engine._warning_scope.playback = {
            n: (changed, enabled)
            for n, _, _, changed, enabled in info["meters"].get("warning_policy", [])}
    summary = engine.run(model=None, max_calls=0)
    clock.complete()
    if work:
        require(engine.work.rows == info["work_turns"], "事项输入没有全部处理")
    require(canonical(engine._mail_checks) == canonical(info["mail_checks"]), "查源调用或次序不符")
    require(engine._recipient_rows == info.get("recipients", []), "直送位置或收件范围")
    if processes:
        require(canonical(engine.state.proofs.status) == canonical(info["process_status"]),
                "校验进程处置或次序")
    if metered:
        require(canonical(engine._warning_scope.record) == canonical(info["meters"].get("warning_policy", [])),
                "不同设备或预警授权版本")
        require(canonical(engine._warnings.checks) == canonical(info["meters"].get("warning_checks")),
                "预警权限核对次序或结果")
        require(canonical(engine._device_status) == canonical(info["device_status"])
                and engine._watch_rows == info["meters"]["owner_controls"], "设备处置或关注次序")
    require(engine.events == [asdict(e) for e in events] and engine._once_rows == info["owner_reads"],
            "入站顺序或本人查阅位置")
    require(canonical(summary) == canonical(info["summary"]), "处理结果")
    require(len(delivered) == len(engine.writes), "接收器行数")
    for i,(line, row) in enumerate(zip(delivered, engine.writes), 1):
        require(all(row[k] == v for k,v in line.items()), f"第 {i} 行写出和接收不同")
    require(canonical(engine.writes) == canonical(info["terminal"]), "终端先后、文字或时间")
    return summary


def save(session, directory, *, detail=None):
    """Use a fresh local directory; never overwrite an existing capture."""
    target = Path(directory)
    require(not str(directory).replace("\\", "/").startswith("//"), "只支持本机目录")
    events, info = snapshot(session, detail=detail)
    data = input_bytes(events)
    body = canonical(info) + b"\n"
    require(len(body) <= 64_000_000 and all(len(line) <= MAX_LINE_BYTES
            for line in data.splitlines(keepends=True)), "超出文件大小上限")
    extra = None if detail is None else canonical(detail) + b"\n"
    require(extra is None or len(extra) <= 1_000_000, "来源说明过大")
    target.mkdir(exist_ok=False)
    for name, raw in (("events.jsonl", data), ("observed.json", body)):
        with (target / name).open("xb") as f:
            f.write(raw)
    if extra is not None:
        with (target / "context.json").open("xb") as f:
            f.write(extra)
    return digest(info)


def read_record(path, size):
    with path.open("rb") as f:
        raw = f.read(size + 1)
    require(len(raw) <= size, "记录超过大小上限")
    try:
        data = json.loads(raw.decode("utf8"), object_pairs_hook=_unique_fields)
        if type(data) is not dict:
            raise ValueError("expected object")
        canonical(data)
    except (TypeError, ValueError, RecursionError):
        raise ValueError("需要有效的 JSON 对象") from None
    return data


def check(directory, expected=None):
    target = Path(directory)
    if str(directory).replace("\\", "/").startswith("//"):
        raise ValueError("只核对本机文件")
    info = read_record(target / "observed.json", 64_000_000)
    key = digest(info)
    if expected is not None:
        require(key == expected, "与另存的采集摘要不同")
    if info.get("format") in (METERS, PROCESSES):
        events = _lane(None, target / "events.jsonl", MAX_EVENTS, 60_000,
                       devices="meters" in info, processes=info["format"] == PROCESSES)
    else:
        events = load_replay(target / "events.jsonl")
    extra = target / "context.json"
    detail = read_record(extra, 1_000_000) if extra.exists() else None
    result = verify(events, info, detail=detail)
    return result, key


def main():
    cli = argparse.ArgumentParser(description="核对本机可信的零模型合成收件记录。不会实际发出提醒。")
    cli.add_argument("directory")
    cli.add_argument("--digest", help="可选，采集时另存的记录摘要")
    args = cli.parse_args()
    try:
        result, key = check(args.directory, args.digest)
    except (ValueError, TypeError, OSError, RuntimeError, OverflowError) as error:
        raise SystemExit(f"未通过，{error}") from None
    print(f"复核通过。{result['received']} 条输入，{result['alerts']} 次提醒，"
          f"{result['answers']} 次答复。逐行核对了内容、顺序和收件进度。")
    print("采集摘要", key)
    if result.get("unanswered"):
        print(f"注意，本轮有 {result['unanswered']} 条普通提问没有回答。复现失败记录不表示提问已完成。")
    print("模拟原受理边界，未重测时延。来源说明只核对是否与采集记录相符。")
    if args.digest is None:
        print("没有提供另存的摘要，仅查记录内部是否一致。")


if __name__ == "__main__":
    main()
