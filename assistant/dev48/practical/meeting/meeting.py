"""Synthetic arrivals, actual dev48 terminal writes, no provider."""
from contextlib import redirect_stdout
from hashlib import sha256
from importlib.metadata import version
from io import StringIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import eventlab
from eventlab.session import LiveInbox, OwnerInput, Source, terminal

HERE = Path(__file__).resolve().parent
TRIAL = HERE.parent.parent
HOST = TRIAL / "envelope"
sys.path.insert(0, str(HOST))
try:
    from personal import Access, PersonalInbox
finally:
    sys.path.pop(0)

DIRECT, PLACE = "只提醒直接提到我的消息", "只提醒地点变更"
TARGET = "请把绢扇交给陈师傅。"
ASK, ONCE = "查来信 绢扇", "只查一次来信 绢扇"
CHECKS = (1250, 3150, 4400, 6100, 9100, 11200)
TEMP = "接下来1秒" + DIRECT
SCENES = [(normal, end, False) for normal in (DIRECT, PLACE) for end in (6000, 9000)]
SCENES += [(DIRECT, end, True) for end in (6000, 9000)]


def inputs(normal, end, late):
    # External input and grants are fixed before choosing a route.
    return sorted([(0, "setup", normal), (1000, "setup", "接下来8秒暂停所有提醒"),
                   (end + 150 if late else 1450, "mail", "fan", TARGET),
                   (2210, "mail", "water", "请清点瓶装水。"), (2300, "place", 1, "东门"),
                   (4700, "mail", "badge", "请核对胸卡。"), (4800, "place", 2, "西门"),
                   (7400, "mail", "paper", "请取回清单。"), (7700, "place", 3, "北门"),
                   (10400, "mail", "box", "请封存纸箱。"), (10700, "place", 4, "南门")])


def commands(normal, end, route):
    rows = [(end, "user", "解除临时暂停")] if end == 6000 else []
    if route in ("全开", "短全开", "漏设常态"):
        rows += [(2000 if route == "全开" else 3000, "user", "/开"), (3200, "user", ASK)]
        if route != "漏设常态":
            rows += [(3600, "user", normal)]
    elif route == "短限开":
        rows += [(3000, "user", TEMP), (3200, "user", ASK)]
    elif route == "单查":
        rows += [(3200, "user", ONCE)]
    elif route == "会后限开":
        rows += [(end + 200, "user", TEMP)]
    else:
        assert route == "会后查"
    if route in ("全开", "短全开", "短限开", "漏设常态"):
        rows += [(4000, "user", "接下来5秒暂停所有提醒")]
    # A visible matching original, including a push, makes another query unnecessary.
    rows += [(end + 600, "if_unread", ASK)]
    return sorted(rows)


class Meeting(LiveInbox):
    now = seq = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        assert not active
        if self.due(self.now):
            return
        if deadline is not None and (not self.rows or deadline < self.rows[0][0]):
            assert deadline > self.now
            self.now = deadline
            return
        if not self.rows:
            assert self.status()["complete"]
            return
        at, kind, *args = self.rows.pop(0)
        assert at >= self.now
        self.now = at
        if kind == "mail":
            self.app.deliver(args[0], 1, direct=True, body=args[1], timeout=0)
        elif kind == "place":
            self.organizer.post("gate", *args, timeout=0)
        elif kind != "if_unread" or not any(
                getattr(n, "mail_status", None) == "current" and "绢扇" in n.text for n in self.notes):
            self.seq += 1
            self.owner.post(self.seq, args[0], timeout=0)
            if kind in ("user", "if_unread"):
                self.actions.append([at, args[0]])
        if not self.rows:
            self.close()


def run(source, plan, probes):
    box = Meeting()
    box.owner, box.organizer = OwnerInput(box), Source(box, "organizer")
    box.notes, box.actions = [], []
    box.rows = sorted(source + plan + [(t, "check", "/查") for t in probes])
    authority = {k: Access(1, True, True) for k in ("fan", "water", "badge", "paper", "box")}

    def write(note):
        acknowledged = terminal(note)
        assert acknowledged is True
        box.notes.append(note)
        return True

    box.app = PersonalInbox(box, authority.get, allow_once=True, receiver=write)
    with redirect_stdout(StringIO()) as output:
        stats = box.app.run(None, max_calls=0)
    assert box.status()["complete"] and stats["calls"] == stats["unrecognized"] == 0
    assert set(stats["by_kind"]) <= {"control", "chat", "answer", "push"}
    assert stats["received"] == len(source) + len(box.actions) + len(probes)
    assert stats["visible"] == len(box.notes) and output.getvalue() == "".join(n.line() for n in box.notes)
    return box.actions, box.notes, stats


def audit(source, normal, end, late, route):
    plan = commands(normal, end, route)
    actions, notes, stats = run(source, plan, CHECKS)
    clean, bare, _ = run(source, plan, ())
    checks = {n.at: n.text for n in notes if n.kind == "answer" and n.at in CHECKS}
    assert list(checks) == list(CHECKS) and clean == actions
    assert [n.line() for n in bare] == [n.line() for n in notes if not (
        n.kind in ("chat", "answer") and n.at in checks)]
    quiet = f"已暂停所有提醒。临时设置到本轮第 9000 毫秒结束。到期后，{normal}。"
    usual = f"当前没有全部暂停，{normal}。"
    assert checks[1250] == quiet
    if route == "漏设常态":
        quiet = quiet.replace(normal, "所有提醒类别已开启")
        usual = "目前没有暂停，所有提醒类别已开启。"
    assert checks[4400] == quiet
    assert checks[6100] == (usual if end == 6000 else quiet)
    assert checks[9100] == checks[11200] == usual
    if route in ("单查", "会后查", "会后限开"):
        assert checks[3150] == quiet
    elif route == "短限开":
        assert DIRECT in checks[3150] and "4000" in checks[3150]
    else:
        assert "所有提醒类别已开启" in checks[3150]

    actual, refusal = [], []
    for n in bare:
        if n.kind == "answer":
            if n.text.endswith("原文「" + TARGET + "」"):
                assert n.mail_status == "current"
                actual.append([n.at, n.kind])
            else:
                assert "未读取正文" in n.text or "未找到" in n.text, n
                if normal == PLACE and route == "会后查":
                    assert "来信提醒已暂停" in n.text
                assert all(v[-1] not in n.text for v in source if v[1] == "mail")
                refusal.append(n.at)
        elif n.kind == "push" and n.text.endswith(" · " + TARGET):
            assert n.mail_status == "current"
            actual.append([n.at, n.kind])
    assert len(actual) + len(refusal) == sum(c in (ASK, ONCE) for _, c in actions) + sum(
        kind == "push" for _, kind in actual)
    # Compare individual subjects and their delivery intervals, never just a total.
    remaining = [n for n in bare if n.kind == "push"]
    missed, extra, delivered = [], [], []
    for t, kind, *args in source:
        if kind == "setup":
            continue
        text = args[-1]
        want = t >= end and (kind == "mail") == (normal == DIRECT)
        matches = [n for n in remaining if t <= n.at <= t + 500 and n.text.endswith(text)]
        if want and not matches:
            missed.append(text)
        for n in matches:
            (delivered if want else extra).append([n.at, text])
            remaining.remove(n)
            want = False
    assert not remaining and not missed and not any("@我 " in n.text for n in notes)
    if route == "漏设常态":
        assert len(extra) == (2 if end == 6000 else 1) and all(t > end for t, _ in extra)
    elif route == "全开":
        assert [t for t, _ in sorted(extra)] == [2300, 2410]
    else:
        assert not extra
    if late:
        assert actual == [[end + 350, "push"]] and refusal == ([] if route == "会后查" else [3200])
    elif route == "会后查" and normal == PLACE:
        assert not actual and refusal == [end + 600]
    else:
        assert actual == [[end + 600 if route.startswith("会后") else 3200, "answer"]] and not refusal
    return dict(route=route, plan=plan, actions=actions, count=len(actions), chars=sum(len(c) for _, c in actions),
                correct=actual, refused_at=refusal, expected_received=delivered, missed=missed, extra=extra,
                final=checks[11200], restored=normal in checks[11200],
                stats=stats, screen=[n.line().rstrip("\n") for n in notes])


def collect():
    if not (__debug__ and sys.flags.isolated and sys.dont_write_bytecode and sys.flags.utf8_mode):
        raise RuntimeError("请用随附的本机试装运行，参数 -I -B -X utf8，不能关闭断言")
    dev = version("agent-event-lab")
    assert dev == "0.4.0.dev48" and sys.prefix != sys.base_prefix
    root = Path(eventlab.__file__).resolve().parent
    assert root.is_relative_to(Path(sys.prefix).resolve()) and sys.flags.optimize == 0
    wheel = TRIAL / f"agent_event_lab-{dev}-py3-none-any.whl"
    with ZipFile(wheel) as z:
        paths = [p for p in z.namelist() if p.startswith("eventlab/") and p.endswith(".py")]
        assert paths and all((root.parent / p).read_bytes() == z.read(p) for p in paths)
    hashes = {p.name: sha256(p.read_bytes()).hexdigest()
              for p in (wheel, HOST / "personal.py", HOST / "direct_mail.py", Path(__file__))}
    records = []
    for normal, end, late in SCENES:
        rows = inputs(normal, end, late)
        routes = ["会后查", "单查", "全开", "短全开", "短限开"]
        if normal == PLACE:
            routes.append("会后限开")
        trials = [audit(rows, normal, end, late, route) for route in routes]
        assert all(t["restored"] for t in trials)
        wait, once = trials[:2]
        if late:
            assert wait["correct"] == once["correct"] and wait["count"] < once["count"]
        elif normal == DIRECT:
            assert wait["count"] == once["count"] and wait["chars"] < once["chars"]
        scene = dict(normal=normal, end=end, late=late, inputs=rows, trials=trials)
        if not late:
            # Negative control differs from 短全开 only by omitting the standing preference.
            negative = audit(rows, normal, end, late, "漏设常态")
            assert negative["actions"] == [p for p in trials[3]["actions"] if p[0] != 3600]
            assert not negative["restored"] and negative["correct"] == trials[3]["correct"]
            scene["negative"] = negative
        records.append(scene)
    main = [r for scene in records for r in scene["trials"]]
    assert len(main) == 32 and sum(len(t["expected_received"]) for t in main) == 58
    assert sum(len(t["extra"]) for t in main) == 12
    assert sum(len(s["negative"]["extra"]) for s in records if "negative" in s) == 6
    return dict(version=dev, python=sys.version.split()[0], sha256=hashes, wheel_py=len(paths),
                probe_ms=CHECKS, allow_once=True, identical_without_probes=True, scenes=records)


if __name__ == "__main__":
    result = collect()
    encoded = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    target = HERE / "实收.json"
    if sys.argv[1:] == ["--check"]:
        saved = json.loads(target.read_bytes())
        recorded_version = saved.pop("python")
        assert saved == {k:v for k,v in json.loads(encoded).items() if k != "python"}
        print("已复跑 32 条操作路径和 4 条漏设对照。记录 Python", recorded_version,
              "本次 Python", result["python"])
    else:
        assert not sys.argv[1:]
    for scene in result["scenes"]:
        print(scene["normal"], scene["end"], "会后才到" if scene["late"] else "会中已到")
        for row in scene["trials"] + ([scene["negative"]] if "negative" in scene else []):
            print(row["route"], row["count"], row["chars"], row["correct"], "拒读", row["refused_at"],
                  "应收已收", len(row["expected_received"]), "漏", len(row["missed"]), "额外", len(row["extra"]))
    print(sha256(encoded).hexdigest())
