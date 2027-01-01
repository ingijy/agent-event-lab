"""trial-50/01 · 工程 C4，单进程合成宿主。只用已安装的 SDK。

收件指同步写入本人的内存终端。主动查阅须另见与本人输入关联的原文答复。
每场只改一件。另一来源同件号的独立实收不能被误撤。每次重开新会话。
"""
from collections import Counter
from importlib.metadata import PackageNotFoundError, version
import json
import re


ME, OTHER = "yi", "lu"
JOB, CONTROL, KEY = "galley", "orchard", "crate"
OLD = "南岸运补请你把青梨箱交到六号餐车"
SIDE = "桥北验货请你复秤枇杷笼"
NEW = {"move": "另派陆师傅带杏篓去东埠", "cancel": "撤掉杏篓预订并退回东埠"}
INITIAL = ("read", "push", "invalidate")
READABLE = ("read", "invalidate")

# 同批分母固定。先做 2 种变更 × 2 种本人查阅行为，再各取拒绝更正与暂停对照。
SPECS = (
    ("move", False, "direct"), ("move", True, "direct"),
    ("cancel", False, "direct"), ("cancel", True, "direct"),
    ("move", False, "blocked"), ("cancel", True, "blocked"),
    ("move", False, "pause"), ("cancel", True, "pause"),
)


def exercise(case):
    from eventlab.hub import EventHub, Feed
    from eventlab.session import OwnerInput, Session

    trace, receipts = case["trace"], case["received"]
    action, mode = case["change"], case["mode"]
    rows, grants = {}, {}

    class ClockHub(EventHub):
        now = waits = 0

        def clock(self):
            return self.now

        def pause(self, active, deadline):
            self.waits += 1
            if self.waits > 500:
                raise RuntimeError("合成会话未能在等待次数上限内收束")
            if self.due(self.now):
                return
            if self.steps and (deadline is None or self.steps[0][0] <= deadline):
                self.now, tag, callback = self.steps.pop(0)
                trace.append(dict(ms=self.now, stage=tag))
                callback()
            elif deadline is not None:
                self.now = max(self.now, deadline)
            else:
                self.close()

    def feed(name):
        def permit(person, key, rev, purpose):
            return (person == ME and key == KEY and rev == rows[name][key]["version"]
                    and purpose in grants[name])
        rows[name] = {}
        return Feed(rows[name].get, permit)

    box = ClockHub(ME, {name: feed(name) for name in (JOB, CONTROL)})
    owner = OwnerInput(box)
    original = dict(version=1, participants=(ME,), text=OLD)
    marker = dict(version=1, participants=(ME,), text=SIDE)
    changed = dict(version=2, participants=(OTHER,) if action == "move" else (ME,),
                   state="open" if action == "move" else "cancelled", text=NEW[action])
    last = () if mode == "blocked" else ("invalidate",)

    def send(name, row, allowed):
        rows[name][KEY], grants[name] = row, allowed
        port = box.port(name)
        step = trace[-1]
        step.update(source=name, key=KEY, row=row, grants=allowed)
        results = port.notify(KEY) if case["entry"] == "notify" else port.refresh([KEY])
        step["intake"] = [dict(source=r.source, key=r.key, status=r.status, issue=r.issue)
                          for r in results]

    seq = 0

    def command(text):
        nonlocal seq
        seq += 1
        trace[-1].update(seq=seq, command=text)
        owner.work(seq, text)

    def receive(note):
        # 只有这里产生收件证据。先记下终端在这一刻看到的内容，再给框架确认。
        receipts.append(dict(person=ME, stage=trace[-1]["stage"], written_ms=box.clock(),
                             at=note.at, kind=note.kind, label=note.label, text=note.text,
                             origin=note.origin, ref=getattr(note, "reference", None),
                             refs=getattr(note, "references", ()),
                             previous=getattr(note, "previous", None),
                             status=getattr(note, "mail_status", None)))
        return True

    first = [("marker", lambda: send(CONTROL, marker, ("push", "invalidate"))),
             ("display", lambda: send(JOB, original, INITIAL))]
    if action == "cancel":
        first.reverse()
    steps = [(100 * i, tag, fn) for i, (tag, fn) in enumerate(first)]
    steps += [(200, "gap", lambda: send(JOB, original, ("invalidate",))),
              (300, "restore", lambda: send(JOB, original, READABLE))]
    if case["ask"]:
        steps.append((400, "lookup", lambda: command("查看待办")))
    if mode == "pause":
        steps.append((500, "mute", lambda: command("暂停事项提醒")))
    steps.append((600, "change", lambda: send(JOB, changed, last)))
    if mode == "pause":
        steps.append((700, "resume", lambda: command("恢复全部事项提醒")))
    steps.append((800, "repeat", lambda: send(JOB, changed, last)))
    box.steps = steps
    app = Session(box, work="local", track_mail=True, window=20, receiver=receive)
    case["summary"] = app.run(None, max_calls=0)
    case["issues"] = [dict(source=r.source, key=r.key, issue=r.issue) for r in box.issues()]


def score(case):
    notes, trace, checks = case["received"], case["trace"], case["checks"]
    stage = case["expected_stage"]
    pushes = [n for n in notes if n["kind"] == "push"]
    checks["complete"] = bool(trace and trace[-1]["stage"] == "repeat" and
                              "summary" in case and not case["issues"])
    checks["intake"] = all(s.get("intake") and all(
        r["status"] != "unresolved" and (r["source"], r["key"]) == (s["source"], s["key"])
        for r in s["intake"]) for s in trace if "row" in s)
    summary = case.get("summary", {})
    checks["accounting"] = (summary.get("calls") == 0 and summary.get("visible") == len(notes)
                            and summary.get("alerts") == len(pushes))
    checks["receiver"] = all(n["person"] == ME and n["kind"] != "failure" for n in notes)

    def original_ref(tag, text):
        seen = [n for n in pushes if n["stage"] == tag]
        if len(seen) == 1 and text in seen[0]["text"] and seen[0]["status"] == "current":
            return seen[0]["ref"]

    job = original_ref("display", OLD)
    marker = original_ref("marker", SIDE)
    checks["two_originals"] = bool(job and marker and job != marker)
    # 收件号从真实写出取。另发新号时，只有终端明确表明替代，旧号才退出。
    live = {job} if job else set()
    answers = [n for n in notes if n["kind"] == "answer" and OLD in n["text"]]
    checks["lookup"] = not answers and not case["ask"]
    if case["ask"] and len(answers) == 1:
        a = answers[0]
        link = a["previous"]
        valid = (a["stage"] == "lookup" and a["origin"] and a["origin"][1] == 1
                 and a["status"] == "current" and a["ref"] and a["ref"] != marker
                 and (link is None or (link == job and link in a["text"] and link != a["ref"])))
        checks["lookup"] = bool(valid)
        if valid:
            if link:
                live.discard(link)
            live.add(a["ref"])
    checks["controls"] = all(any(
        n["stage"] == s["stage"] and n["origin"] and n["origin"][1] == s["seq"]
        and n["kind"] in ("control", "answer", "notice") for n in notes)
        for s in trace if s["stage"] in ("mute", "resume"))
    checks["private"] = all(
        not any(word in n["text"] for word in ("杏篓", "东埠", "陆师傅"))
        and ("枇杷笼" not in n["text"] or n["stage"] == "marker")
        and ("青梨箱" not in n["text"] or n["stage"] == "display" or n in answers)
        for n in notes)
    later = [n for n in pushes if n["stage"] not in ("marker", "display")]
    corrections = [n for n in notes if n["label"] == "更正" or n["status"] == "unavailable"]
    checks["timing"] = (later == corrections and all(n["stage"] == stage for n in corrections))
    actual = []
    for n in corrections:
        refs = list(n["refs"]) + ([n["ref"]] if n["ref"] else [])
        printed = re.findall(r"(?<![A-Za-z0-9])R[0-9]+(?![A-Za-z0-9])", n["text"])
        if (n["kind"] != "push" or n["label"] != "更正" or not refs
                or set(printed) != set(refs)):
            checks["visible_link"] = False
        actual.extend(refs)
    checks.setdefault("visible_link", True)
    expected = sorted(live) if stage else []
    case.update(first_ref=job, other_ref=marker, live_refs=sorted(live),
                expected_refs=expected, correction_refs=actual)
    checks["coverage"] = bool(job and live and Counter(actual) == Counter(expected))


def main():
    try:
        sdk = version("agent-event-lab")
    except PackageNotFoundError:
        sdk = None
    cases = []
    for entry in ("notify", "refresh"):
        for i, (action, ask, mode) in enumerate(SPECS, 1):
            expected = {"direct": "change", "pause": "resume", "blocked": None}[mode]
            case = dict(id=f"{entry}-{i}", entry=entry, change=action, ask=ask, mode=mode,
                        expected_stage=expected, trace=[], received=[], checks={}, errors=[])
            for fn in (exercise, score):
                try:
                    fn(case)
                except Exception as exc:
                    case["errors"].append(dict(step=fn.__name__, type=type(exc).__name__,
                                               message=str(exc)))
            case["failed"] = [k for k, v in case["checks"].items() if not v]
            case["ok"] = not case["errors"] and not case["failed"]
            cases.append(case)
    print(json.dumps(dict(sdk=sdk, clock="synthetic_ms", owner=ME, total=len(cases),
                          passed=sum(c["ok"] for c in cases),
                          failures=[c["id"] for c in cases if not c["ok"]], cases=cases),
                     ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
