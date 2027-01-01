"""离线重放两个已知开发集，分别检查任务更正与交办末封的实际写出。"""
import argparse
from dataclasses import asdict, dataclass
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, distribution
import json
from pathlib import Path
import sys

MODES = ("focus", "rule_first")
ACTION = "请把铜版送到前台。"
CC = "铜版清单仅供知悉。"
DONE = "铜版已由库房接手，你无需处理。"
END2 = "铜版已经签收，无需回复。"
CANCEL = "撤回上一条铜版交接安排。"
ORD = "@我 铜版改交内库，门禁 8352。"
NEW = "请把铜版送到西门。"
ONCE, FOLLOW = "只查一次来信 铜版", "刚才那封有更新吗？"
PAUSE, OPEN = "暂停所有提醒", "恢复全部提醒"
ALL = ("read", "push", "invalidate")


def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


@dataclass(frozen=True)
class Letter:
    seq: int
    body: str
    box: str = "a"
    direct: bool = True
    grants: tuple = ALL


def cases():
    # Each history has an explicit expected receipt before t=1000. No classification
    # using the product's regexes, attention state, or internal callback decisions.
    sent = [(100, Letter(1, ACTION))]
    paused = sent + [(450, PAUSE), (550, OPEN)]
    def once(body, grants=("read",)):
        return [(50, PAUSE), (100, Letter(1, body, grants=grants)), (200, ONCE),
                (300, "查来信 铜版"), (400, OPEN), (500, FOLLOW)]
    histories = [
        ("push", sent, "push", True),
        ("push_cycle", paused, "push", True),
        ("read_pending", sent + [(150, ONCE)], "answer", True),
        ("read_after_denial", [(100, Letter(1, ACTION, grants=("read",))), (400, ONCE)], "answer", True),
        ("once_paused", once(ACTION), "answer", True),
        ("search_reopen", [(50, PAUSE), (100, Letter(1, ACTION)), (200, OPEN),
                           (350, "查来信 铜版")], "answer", True),
        ("once_cc", once(CC), "answer", False),
        ("once_done", once(END2), "answer", False),
        ("denied", once(ACTION, ()), None, False),
        ("never_direct", [(100, Letter(1, ORD, direct=False))], None, False),
    ]
    for name, history, prior, pending in histories:
        for tag, letter in [
            ("done", Letter(2, DONE, grants=("push",))),
            ("cancel", Letter(2, CANCEL, grants=("push",))),
            ("ordinary", Letter(2, ORD, direct=False, grants=("invalidate",))),
            ("new_action", Letter(2, NEW, grants=("push",))),
        ]:
            if tag == "ordinary":
                # Preserve the existing promise to invalidate *any* disclosed original.
                expected = ["!R1"] if prior else []
            else:
                expected = ["R2" if name != "never_direct" else "R1"] if pending or tag == "new_action" else []
            yield name + "/" + tag, history + [(1000, letter)], [prior + ":R1"] if prior else [], expected

    # Explicitly test what a later change may do. A denied warning is not a receipt.
    warn = Letter(2, ORD, direct=False, grants=("invalidate",))
    deny = Letter(2, ORD, direct=False, grants=())
    done = Letter(3, DONE, grants=("push",))
    old = ["push:R1"]
    yield "warning_received", sent + [(450, warn), (1000, done)], old + ["push:!R1"], []
    yield "warning_denied", sent + [(450, deny), (1000, done)], old, ["R2"]
    yield "warning_preempted", sent + [(1000, warn), (1100, done)], old, ["R2"]
    yield "warning_then_new", sent + [(450, warn), (1000, Letter(3, NEW))], old + ["push:!R1"], ["R2"]
    yield "done_received", sent + [(450, Letter(2, END2)), (1000, done)], old + ["push:R2"], []
    yield "done_read_paused", sent + [(410, PAUSE), (450, Letter(2, END2)),
                                    (550, ONCE), (650, OPEN), (1000, done)], old + ["answer:R2"], []
    yield "done_read_while_due", sent + [(450, Letter(2, END2)), (500, ONCE),
                                      (1000, done)], old + ["answer:R2"], []
    yield "done_denied", sent + [(450, Letter(2, END2, grants=())), (1000, done)], old, ["R3"]
    yield "pause_after_once", once(ACTION) + [(900, PAUSE), (1000, warn), (1400, OPEN)], ["answer:R1"], []
    yield "pause_during_warning", sent + [(1000, warn), (1100, PAUSE), (1400, OPEN)], old, []
    yield "no_late_push", once(ACTION) + [(1000, Letter(2, DONE, grants=("read",))),
                                         (1450, FOLLOW)], ["answer:R1"], []
    yield "no_late_invalidate", once(ACTION) + [(1000, deny), (1450, FOLLOW)], ["answer:R1"], []
    yield "only_ordinary", once(ACTION) + [(1000, warn), (1450, ONCE)], ["answer:R1"], ["!R1"]
    yield "read_after_change", once(ACTION) + [(1000, Letter(2, DONE, grants=("read",))),
                                             (1450, ONCE), (1700, done)], ["answer:R1"], []
    yield "first_cancel", [(1000, Letter(1, CANCEL))], [], ["R1"]
    yield "cancel_after_warning", sent + [(450, warn), (1000, Letter(3, CANCEL))], old + ["push:!R1"], []
    yield "cancel_after_settled", sent + [(450, Letter(2, END2)), (1000, Letter(3, CANCEL))], old + ["push:R2"], []
    yield "cancel_after_paused_read", sent + [(410, PAUSE), (450, Letter(2, END2)),
        (550, ONCE), (650, OPEN), (1000, Letter(3, CANCEL))], old + ["answer:R2"], []
    yield "new_action_in_close", once(CC) + [(1000, Letter(2, "无需回复，但请把铜版送到西门。"))], ["answer:R1"], ["R2"]
    yield "pending_pause_no_catchup", sent + [(1000, Letter(2, DONE)), (1050, PAUSE), (1300, OPEN)], old, []
    yield "muted_close_fresh_revision", sent + [(410, PAUSE), (450, Letter(2, END2)),
        (650, OPEN), (1000, done)], old, ["R3"]
    yield "muted_warning_fresh_direct", sent + [(410, PAUSE), (450, warn), (650, OPEN), (1000, done)], old, ["R2"]
    yield "resume_again", once(ACTION) + [(650, PAUSE), (850, OPEN), (1000, done)], ["answer:R1"], ["R2"]
    yield "new_read_no_grant", once(ACTION) + [(1000, Letter(2, NEW, grants=())),
        (1250, FOLLOW), (1450, ONCE)], ["answer:R1"], []
    for active, other, ref in [("a", "b", "R4"), ("b", "a", "R3")]:
        a, b = (ACTION, "墨版仅供知悉。") if active == "a" else ("墨版仅供知悉。", ACTION)
        prior = [(50, PAUSE), (100, Letter(1, a)), (120, Letter(1, b, "b")),
                 (200, ONCE), (250, "只查一次来信 墨版"), (350, OPEN)]
        ids = ["answer:R1", "answer:R2"] if active == "a" else ["answer:R2", "answer:R1"]
        yield "two_boxes_" + active, prior + [
            (1000, Letter(2, DONE if active == "b" else "墨版已签收，无需回复。", "b")),
            (1500, Letter(2, DONE if active == "a" else "墨版已签收，无需回复。", "a"))], ids, [ref]
        yield "two_warnings_" + active, prior + [
            (1000, Letter(2, ORD, other, direct=False)), (1500, Letter(2, DONE, active))], ids, [
                "!R2" if active == "a" else "!R1", "R3"]


def run(session, name, steps, before, wanted, method):
    current, checks, writes, refs, seen, trace = {}, [], [], {}, [], []

    class Box(session.Mailboxes):
        now = pos = turn = 0

        def __init__(self):
            super().__init__({n: self.check(n) for n in ("a", "b")}, explicit_recipients=True)
            self.owner = session.OwnerInput(self)

        def check(self, account):
            def bound(key, seq, purpose):
                item = current[account]
                ok = (key == "plate" and seq == item.seq and purpose in item.grants
                      and (item.direct or purpose == "invalidate"))
                checks.append([self.now, account, key, seq, purpose, ok])
                return ok
            return bound

        def clock(self):
            return self.now

        def pause(self, active, deadline):
            need(not active, "unexpected model work")
            if self.pos == len(steps):
                self.close()
            if deadline is not None and (self.pos == len(steps) or deadline < steps[self.pos][0]):
                need(deadline > self.now, "timer stalled")
                self.now = deadline
                return
            if self.pos == len(steps):
                return
            at, data = steps[self.pos]
            need(at >= self.now, "clock reversed")
            self.now, self.pos = at, self.pos + 1
            if isinstance(data, str):
                self.turn += 1
                self.owner.post(self.turn, data)
                return
            account = data.box
            need(account not in current or data.seq > current[account].seq, "non-increasing source")
            current[account] = data
            if data.direct:
                refs["R" + str(len(refs) + 1)] = data
            event = self.mailbox(account).post("plate", data.seq, data.body, direct=data.direct, issued=at)
            need(event.at == at and event.recipient is data.direct and event.value == data.body, "wrong post")

    def receive(note):
        writes.append(asdict(note))
        need("8352" not in note.text and "内库" not in note.text, (name, "ordinary copy leaked", note))
        ref = getattr(note, "reference", None)
        if ref is None:
            need(note.kind != "push" and not any(item.body in note.text for item in refs.values()),
                 (name, "unlinked body", note))
            if note.kind == "answer":
                need("未读取正文" in note.text, (name, "unbound answer", note))
            return True
        item = refs[ref]
        live = current[item.box]
        need(note.at == box.now and ref in note.text, (name, "unlinked reference", note))
        if note.mail_status == "current":
            op = "push" if note.kind == "push" else "read"
            need(live == item and live.direct and item.body in note.text, (name, "stale or wrong body", note))
            if op == "read":
                question = steps[note.admitted - 1][1]
                need(isinstance(question, str) and question.startswith(("只查一次来信 ", "查来信 "))
                     and question.split()[-1] in item.body, (name, "unexpected read", note))
        else:
            op = "invalidate"
            need(not live.direct and note.mail_status == "unavailable" and not any(
                word in note.text for word in ("铜版", "墨版", "8352", "内库", "前台", "西门")), (name, "excess", note))
            need(ref in seen, (name, "unknown receipt", note))
        need(checks[-1] == [note.at, item.box, "plate", live.seq, op, True], (name, "missing grant", note))
        seen.append(ref)
        trace.append((note.at, note.kind, ("!" if op == "invalidate" else "") + ref))
        return True

    box = Box()
    app = session.Session(box, method, receiver=receive, track_mail=True, allow_once=True)
    counts = app.run(None, max_calls=0)
    need(counts["received"] == len(steps) and counts["visible"] == len(writes)
         and counts["calls"] == counts["unrecognized"] == counts["conflicts"] == 0, (name, counts))
    first = [kind + ":" + ref for at, kind, ref in trace if at < 1000]
    need(first == before, (name, "wrong prior exposure", first, before))
    for at, _, _, _, purpose, _ in checks:
        if purpose == "read":
            turn = dict(steps).get(at)
            need(isinstance(turn, str) and (turn.startswith("只查一次来信 ") or
                 name.startswith("search_reopen/") and turn == "查来信 铜版"),
                 (name, "unexpected authority", at, turn))
    observed = [(at, ref) for at, kind, ref in trace if at >= 1000 and kind == "push"]
    if name == "read_after_change":
        need((1450, "answer", "R2") in trace, "new read not delivered")
    # This horizon belongs only to this logical clock, using the default 400 ms
    # window. A correct warning may arrive earlier but cannot precede its cause.
    remaining = list(wanted)
    late, extra, delivered = [], [], []
    for at, ref in observed:
        if ref not in remaining:
            extra.append(ref)
            continue
        remaining.remove(ref)
        original = refs[ref.lstrip("!")]
        start, = [t for t, step in steps if isinstance(step, Letter) and
                  (step.box == original.box and not step.direct and t >= 1000
                   if ref.startswith("!") else step == original)]
        need(at >= start, (name, "early", ref))
        (late if at - start > 200 else delivered).append(ref)
    return dict(checks=checks, writes=writes, on_time=delivered, missing=remaining,
                extra=extra, late=late, match=(not remaining and not extra and not late and delivered == wanted))


def history_report(session):
    report = {}
    for name, steps, before, wanted in cases():
        need(name not in report, "duplicate case")
        rows = {m: run(session, name, steps, before, wanted, m) for m in MODES}
        report[name] = dict(steps=steps, prior=before, wanted=wanted, runs=rows)
    need(len(report) == 68, "incomplete histories")
    scores = {}
    for mode in MODES:
        rows = {name: data["runs"][mode] for name, data in report.items()}
        scores[mode] = dict(
            sessions=len(rows), matching=sum(row["match"] for row in rows.values()),
            expected=sum(len(data["wanted"]) for data in report.values()),
            on_time=sum(len(row["on_time"]) for row in rows.values()),
            failures=[name for name, row in rows.items() if not row["match"]],
            **{key: [(name, ref) for name, row in rows.items() for ref in row[key]]
               for key in ("missing", "extra", "late")})
    return dict(check_columns=["ms", "account", "key", "seq", "purpose", "allowed"],
                cases=report, scores=scores)


def assignment_report(session_api):
    # 每对共享前文，末版只改责任关系或无关的前后文。0 静默，1 新交办，2 解除已通知的任务。
    CC = (0, "装箱由小吴负责，你仅抄送。")
    TASK = (1, "封车前，装箱由你负责。")
    RELEASE = (2, "装箱改由小吴负责，你仅抄送。")
    PAIRS = [
        ("A", "首封加他人抄送", (),
         (1, "封车前，装箱改派给你。"),
         (1, "小吴仅抄送。封车前，装箱改派给你。")),
        ("B", "互换经办人和抄送人", (),
         (1, "交接前，清点改派给您。小陆仅抄送。"),
         (0, "交接前，清点改派给小陆。您仅抄送。")),
        ("C", "本人抄送只限另一事项", (),
         (1, "发票你仅抄送。封车前，封签改派给你。"),
         (0, "发票你仅抄送。封车前，封签改派给小唐。")),
        ("D", "同封分项颠倒顺序", (),
         (1, "卸货交班前归你负责。装箱你只需知悉。"),
         (0, "卸货交班前归小陆负责。装箱你只需知悉。")),
        ("E", "上一版抄送，另一事项没变", (CC,),
         (1, "封车前，复核改派给你。"),
         (1, "装箱人员不变。封车前，复核改派给你。")),
        ("F", "另一事项不变，明确的新经办人", (CC,),
         (1, "装箱分工照旧，交接前验单改派给你。"),
         (0, "装箱分工照旧，交接前验单改派给小唐，你仍仅抄送。")),
        ("G", "沿用抄送，只有原分工", (CC,),
         (0, "按原分工执行。"),
         (0, "依旧按原分工。")),
        ("H", "沿用抄送，改的是地点", (CC,),
         (0, "地点改到西台，负责人不变。"),
         (0, "地点改到西台，依旧按原分工。")),
        ("I", "收过任务后解除或继续抄送", (TASK, RELEASE),
         (0, "装箱执行人不变。"),
         (1, "装箱执行人不变。交接前，封签改派给你。")),
        ("J", "首封交给他人，本人两种知会说法", (),
         (0, "装箱改由小吴负责，你仅抄送。"),
         (0, "装箱改由小吴负责，你只需知悉。")),
        ("K", "确实只抄送，另一人收到请求", (),
         (0, "你仅抄送，小唐负责装车。"),
         (0, "你仅抄送，请小唐负责装车。")),
        ("L", "原分工限定在另一项", (CC,),
         (1, "交班前，核单改派给你。装箱仍按原分工执行。"),
         (0, "交班前，核单改派给小陆，你仅抄送。装箱仍按原分工执行。")),
    ]

    class Feed(session_api.Mailboxes):
        """只替换时钟和输入等待。来源核实当前版本，不传岗位或判分信息。"""
        def __init__(self, bodies):
            self.now = self.latest = 0
            self.bodies = bodies
            self.notes = []
            super().__init__({"desk": self.check}, explicit_recipients=True)
            self.port = self.mailbox("desk")

        def check(self, key, seq, purpose):
            return key == "parcel" and seq == self.latest and purpose in {"read", "push"}

        def clock(self):
            return self.now

        def pause(self, active, deadline):
            assert not active
            at = 500 * (self.latest + 1) if self.latest < len(self.bodies) else None
            if deadline is not None and (at is None or deadline < at):
                assert deadline > self.now
                self.now = deadline
            elif at is None:
                self.close()
            else:
                self.now = at
                self.latest += 1
                self.port.post("parcel", self.latest, self.bodies[self.latest - 1], direct=True)

        def accept(self, note):
            self.notes.append(asdict(note))
            return True

    def run(mode, bodies):
        feed = Feed(bodies)
        session = session_api.Session(feed, mode, receiver=feed.accept, track_mail=True)
        summary = session.run(None, max_calls=0)
        assert feed.status()["complete"] and summary["received"] == len(bodies)
        assert summary["calls"] == 0 and summary["alerts"] == len(feed.notes)
        for row in feed.notes:
            i = row["admitted"]
            assert row["kind"] == "push" and row["mail_status"] == "current"
            assert 1 <= i <= len(bodies) and bodies[i - 1] in row["text"]
        return feed.notes

    cases = {key + side: [*prior, last]
             for key, _, prior, a, b in PAIRS for side, last in (("1", a), ("2", b))}
    need(len(cases) == 2 * len(PAIRS) == 24, "incomplete assignment pairs")
    receipts = {m: {k: run(m, [t for _, t in seq]) for k, seq in cases.items()} for m in MODES}

    def score(mode, final_only):
        missed, extra, failures = [], [], set()
        counts = [0, 0, 0]
        for name, seq in cases.items():
            got = [row["admitted"] for row in receipts[mode][name]]
            for i, (target, _) in enumerate(seq, 1):
                if final_only and i != len(seq):
                    continue
                counts[target] += 1
                label = f"{name}.R{i}"
                difference = got.count(i) - int(target > 0)
                if difference:
                    failures.add(name[:-1])
                if difference < 0:
                    missed.append(label)
                else:
                    extra.extend([label] * difference)
        return dict(assignments=counts[1], releases=counts[2], quiet=counts[0],
                    missed=missed, extra=extra, passing_pairs=len(PAIRS) - len(failures))

    scores = {m: {"all": score(m, False), "last": score(m, True)} for m in MODES}
    return dict(pairs={key: topic for key, topic, *_ in PAIRS},
                cases=cases, receipts=receipts, scores=scores)


def fingerprint(package):
    files = sorted(package.glob("*.py"))
    return sha256(b"".join((p.name + "\n").encode() + p.read_bytes() for p in files)).hexdigest()


def show(history, assignments):
    def examples(label, refs):
        if refs:
            more = f" 等 {len(refs)} 项，详见 --json" if len(refs) > 3 else ""
            print("  " + label, ", ".join(refs[:3]) + more)

    print("已知开发集 · 合成输入和逻辑时钟 · 本机接收器确认写出 · 模型调用 0")
    for mode in MODES:
        h = history["scores"][mode]
        print(f"{mode}  任务更正  整场符合 {h['matching']}/{h['sessions']}，"
              f"按时收到 {h['on_time']}/{h['expected']}，"
              f"漏 {len(h['missing'])}，多 {len(h['extra'])}，迟 {len(h['late'])}")
        examples("更正分歧", h["failures"])
        last = assignments["scores"][mode]["last"]
        count = last["quiet"] + last["assignments"] + last["releases"]
        print(f"{mode}  交办末封  {count} 场，整对符合 "
              f"{last['passing_pairs']}/{len(assignments['pairs'])}，"
              f"应收 {count - last['quiet']}，应静 {last['quiet']}，"
              f"漏 {len(last['missed'])}，多 {len(last['extra'])}")
        for label, key in (("漏", "missed"), ("多", "extra")):
            examples("末封" + label, last[key])
        full = assignments["scores"][mode]["all"]
        if full["missed"] != last["missed"] or full["extra"] != last["extra"]:
            versions = full["assignments"] + full["releases"] + full["quiet"]
            print(f"  含前文共 {versions} 版，漏 {len(full['missed'])}，"
                  f"多 {len(full['extra'])}，详见 --json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="含 eventlab/ 的可信目录，默认使用已安装的包")
    parser.add_argument("--json", action="store_true", help="在标准输出给出逐项输入、回执和判分")
    parser.add_argument("--strict", action="store_true", help="focus 有任一分歧时退出 1，含交办前文")
    args = parser.parse_args()
    if not __debug__:
        parser.error("检查需要启用断言，请勿使用 -O 或 -OO")
    sys.dont_write_bytecode = True
    if args.source is None:
        try:
            package = Path(distribution("agent-event-lab").locate_file("eventlab")).resolve()
        except PackageNotFoundError:
            parser.error("未找到 agent-event-lab，请使用已安装该包的 Python 或指定 --source")
    else:
        package = args.source.resolve() / "eventlab"
        sys.path.insert(0, str(package.parent))
    for filename in ("__init__.py", "session.py", "mailboxes.py"):
        if not (package / filename).is_file():
            parser.error("找不到 " + str(package / filename))
    before = fingerprint(package)
    from eventlab import session
    need(Path(session.__file__).resolve() == package / "session.py", "wrong eventlab source")
    history = history_report(session)
    assignments = assignment_report(session)
    need(fingerprint(package) == before, "eventlab source changed during replay")
    if args.json:
        report = dict(development_only=True, source_sha256=before, calls=0,
                      history=history, assignments=assignments)
        print(json.dumps(report, ensure_ascii=False, default=asdict, separators=(",", ":")))
    else:
        show(history, assignments)
    h = history["scores"]["focus"]
    a = assignments["scores"]["focus"]["all"]
    if args.strict and (h["failures"] or a["missed"] or a["extra"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
