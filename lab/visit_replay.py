"""Reconstruct what was known at each decision. Never ask a second question."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from .visit import Visit, message, POLICIES

DATA = Path(__file__).resolve().parents[1] / "evidence" / "visit"


def check(ok, label):
    if not ok:
        raise ValueError(label)


def lines(name):
    return [json.loads(line) for line in (DATA / name).read_bytes().splitlines()]


def questions(events):
    """Replay the recorded decision ticks. This cannot predict OS wake-up times."""
    scenes = json.loads((DATA / "scenes.json").read_bytes())
    cards = {p.name: sha256(p.read_bytes()).hexdigest() for p in (DATA / "cards").glob("*.png")}
    # Reference outcomes are outside the policy. Position here selects events to score.
    expected = ("东门", "南门", "核实", "南门", "东门", "超时", None, "取消", "东门", "北门")
    history, trials, late_cards = [], set(), 0
    active = False
    check(events and events[0]["kind"] == "warm" and events[-1]["kind"] == "end", "log ends")
    check(sum(e["kind"] in {"warm", "end"} for e in events) == 2, "log framing")
    for e in events:
        kind = e["kind"]
        if kind in {"warm", "image"}:
            card = e["data"]
            check(cards[card["file"]] == card["sha256"], "calendar image checksum")
        if kind == "begin":
            check(not active, "unclosed trial")
            active = True
            pair = e["batch"], e["case"]
            check(pair not in trials, "duplicate trial")
            trials.add(pair)
            scene = scenes[pair[1]]
            states = {name: Visit(scene["choice"]) for name in POLICIES}
            answers, writing = [], None
            first_card = True
            for v in states.values():
                check(v.arrive(0, 0), "first card")
            ask_at = None
            clock = 0
            continue
        if not active:
            check(kind in {"warm", "end"}, "missing begin")
            continue
        now = e["decision"] if kind == "receipt" else e["at"]
        check(clock <= now < float("inf"), "nonmonotonic record")
        clock = now
        if writing is not None:
            check(kind == "written", "incomplete receipt")
        if kind == "office":
            source = "notice" if ask_at is None else "action"
            check(e["text"] == scene[source] and e["text"], "notice mismatch")
            for v in states.values():
                v.notice(e["at"], e["posted"], e["text"])
        elif kind == "carrier":
            for v in states.values():
                check(v.arrive(e["at"], e["posted"]) == e["read"], "unexpected OCR decision")
        elif kind == "image":
            check(e["origin"] <= e["release"] <= e["at"], "time of image release")
            check(card["file"] == ("01.png" if first_card else scene["card"]), "wrong card")
            first_card = False
            late_cards += int(all(v.closed for v in states.values()))
            for v in states.values():
                v.decode(e["at"], card["text"])
        elif kind == "withdraw":
            check(ask_at is not None and scene["action"] == "stop", "unexpected withdrawal")
            for v in states.values():
                v.withdraw(e["at"])
        elif kind == "ask":
            ask_at = e["at"]
            immediate = {v.ask(ask_at) for v in states.values()}
            check(len(immediate) == 1, "instant disagreement")
            instant = immediate.pop()
        elif kind == "receipt":
            check(ask_at is not None and e["decision"] >= ask_at, "early reply")
            check(e["result"] is not None, "silence is not a reply")
            if e["method"] == "instant":
                check(not answers and instant == e["result"], "instant replay")
            else:
                check(e["method"] == "candidate", "method")
                for name, v in states.items():
                    check(v.decide(e["decision"], name) == e["result"], "answer disagreement")
            check(e["text"] == message(e["result"]), "body")
            writing = e
        elif kind == "written":
            check(writing and writing["method"] == e["method"] and e["at"] >= writing["decision"], "write")
            answers.append((writing["method"], writing["result"], e["at"] - ask_at))
            writing = None
        elif kind == "finish":
            check(all(v.closed and v.decide(e["at"]) is None for v in states.values()), "not closed")
            check(answers and answers[0][0] == "instant", "missing instant answer")
            candidate = [r for method, r, _ in answers if method == "candidate"]
            finals = [r for r in candidate if r != "核实中"]
            want = expected[pair[1]]
            check(finals == ([] if want is None else [want]), "final mismatch")
            check(candidate.count("核实中") == int(pair[1] in {4, 5, 8}), "progress mismatch")
            history.append((pair, answers, want))
            active = False
        else:
            raise ValueError(kind)
    check(not active and trials == {(b, i) for b in range(2) for i in range(10)}, "incomplete log")
    comparable = [h for h in history if h[0][1] < 5]
    return {
        "total": len(trials), "first": history[0][1], "late_cards": late_cards,
        "subset": len(comparable),
        "instant": sum(a[0][1] == want for _, a, want in comparable),
        "checked": sum(a[-1][1] == want for _, a, want in comparable),
        "progress_ms": [ms for _, rows, _ in history for _, value, ms in rows if value == "核实中"],
        "timeout_ms": [ms for _, rows, _ in history for _, value, ms in rows if value == "超时"],
    }


# The stress fixture uses the same decoded card texts and controlled notification times.
NOTICES = {
    "本场取消": ("上午场活动取消", 148), "改北门": ("上午场改在北门集合", 148),
    "他场取消": ("下午场活动取消", 148), "较旧取消": ("上午场活动取消", 40),
    "同刻取消": ("上午场活动取消", 50), "场次未选": ("上午场活动取消", 148),
}


def run_policy(inputs, decide_ms, policy, progress_ms=30):
    start = 143
    choice = "" if any(k == "场次未选" for k, _ in inputs) else "09:00"
    v = Visit(choice)
    v.arrive(1, 0)
    v.decode(12, "OPEN DAY SOUTH GATE REV 08")
    v.arrive(142, 50)
    v.ask(start)
    check(v.decide(start + progress_ms, policy) == "核实中", "initial feedback")
    for op, t in inputs:
        if op == "本人撤回":
            v.withdraw(start + t)
        elif op == "图片":
            v.decode(start + t, "OPEN DAY EAST GATE REV 09")
        else:
            content, posted = NOTICES[op]
            v.notice(start + t, posted, "青屿开放日，" + content + "。")
    result = v.decide(start + decide_ms, policy)
    if v.pending is not None:
        v.decode(start + decide_ms + 3, "OPEN DAY EAST GATE REV 09")
    v.notice(start + decide_ms + 4, 148, "青屿开放日，上午场活动取消。")
    check(v.closed and v.decide(start + decide_ms + 5, policy) is None, "late reply")
    return result


def stress(log):
    expected = {"本场取消": "取消", "改北门": "北门", "他场取消": "超时",
                "本人撤回": None, "图片": "东门", "迟图": "超时"}
    check(len(log) == 12 * 15, "timed experiment size")
    counts, seen = Counter(), set()
    for i in range(0, len(log), 15):
        parts = log[i:i+15]
        run, op = parts[0]["run"], parts[0]["op"]
        seen.add((run, op))
        check(all((e["run"], e["op"]) == (run, op) for e in parts), "trial labels")
        check([e["kind"] for e in parts] == ["ask"] + ["step", "flush"] * 3 + ["input"]
              + ["step", "flush"] * 3 + ["end"], "step order")
        event = parts[7]
        check(parts[6]["at"] <= event["at"] <= event["processed"] <= parts[8]["at"], "clock")
        check(event["at"] >= 150 if op == "迟图" else event["processed"] < 150 <= parts[8]["at"],
              "trial outside planned timing")
        for j in (1, 8):
            check({e["method"] for e in parts[j:j+6:2]} == set(POLICIES), "missing policy")
            for record, done in zip(parts[j:j+6:2], parts[j+1:j+6:2]):
                policy = record["method"]
                check(policy == done["method"] and parts[j]["at"] == record["at"] <= done["at"], "write")
                check(record["text"] == message(record["code"]), "receipt text")
                if j == 1:
                    check(record["code"] == "核实中", "progress")
                    continue
                inputs = [("图片" if op == "迟图" else op, event["at"])]
                result = run_policy(inputs, record["at"], policy, parts[1]["at"])
                check(record["code"] == result, "timed replay")
                counts[policy] += result == expected[op]
    check(seen == {(b, k) for b in [0, 1] for k in expected}, "missing scenario")
    return [counts[k] for k in POLICIES]


def report():
    q = questions(lines("events.jsonl"))
    result = stress(lines("delays.jsonl"))
    boundaries = json.loads((DATA / "boundaries.json").read_bytes())
    for row in boundaries:
        for name in POLICIES:
            value = run_policy(row["inputs"], row["decide_ms"], name)
            check(value == row["results"][name], "boundary replay")
    check(len(boundaries) == 34, "case count")
    print("  首次问路，" + "，".join(f"{value} {ms:.2f} 毫秒" for _, value, ms in q["first"]))
    print(f"  无后续公告且需要答复的 {q['subset']} 问，立即答符合 {q['instant']} 次，核对后 {q['checked']} 次。")
    print(f"  {q['total']} 问中有 {q['late_cards']} 张图在终止后才读到，没有追发。")
    print("  两次超时提示实际写完耗时 " + " 和 ".join(f"{v:.2f}" for v in q["timeout_ms"]) + " 毫秒。")
    print("  故意停顿后，" + "，".join(f"{k} {n}/12" for k, n in zip(POLICIES, result)))
    print("  另有 34 个模拟边界用例，复算三种做法都与各自历史输出一致。")
    return q, result
