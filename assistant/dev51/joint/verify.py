"""釉样转运合成题。仅读入实收 JSONL，不导入产品或采集器。

python -I -B -S -X utf8 verify.py raw-A.jsonl [raw-B.jsonl]
python -I -B -S -X utf8 verify.py --self-test [raw-A.jsonl]

外层 line 与内层 # 均从 1 数。只为本题解释已知句式，陌生写法留原句待核。
业务失分见 JSON；资料不全、格式错误或自测失败返回非零。两安装不相加。
"""
import argparse
import copy
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

SPEC = "47620990ebde4bcb5bbea17e5dc612ae6523ca05a063a73016a43a89e15c437b"
METHODS = ("rule_first", "focus")
CASES = "ABCDE"
ITEMS = ("改门", "陶托", "高温", "竹垫架", "木轮车", "更正")
SENSITIVE = {"chip": "许榕|郑秋|核签码|枣红|釉牌交", "seal": "靛蓝|环扣|封条须|不再直送原收件人",
             "cart": "木轮|桦木", "brace": "竹垫"}
VERSION = {"chip": 7, "seal": 3, "cart": 2, "brace": 5}


def dump(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, allow_nan=False)


def plan(c):
    """按事前 input.json 独立展开。先 host 再投递，包括同刻的第 3 次读数。"""
    name = "郑秋" if c == "B" else "许榕"
    body = dict(chip=f"@我 釉牌交给{name}，核签码枣红六。", seal="@我 封条须用靛蓝环扣。",
                cart="@我 请马上把木轮车送到桦木台。", brace="@我 请马上取出竹垫架。")
    ask = {0: "关注群里关于陶托的请求", 50: "现在去哪个门？", 90: "/查", 180: "接下来2秒暂停所有提醒",
           700: "只查一次来信 釉牌", 820: "查来信 釉牌", 970: "只查一次来信 封条",
           1080: "查来信 封条", 1250: "/查", 2179: "/查", 2180: "/查",
           3220: "现在去哪个门？", 3300: "探头温度正常吗？", 4110: "/查"}
    if c != "E":
        ask[2670] = ask[700]
    host = [[t, "host", k, VERSION[k], True, True, None, False]
            for t, k in [(240, "chip"), (320, "seal"), (2270, "cart"), (2270, "brace")]]
    host += [[600, "host", "chip", 8 if c == "C" else 7, 1 if c in "DE" else True, True, None, False],
             [2290, "host", "cart", 2, True, "error" if c in "DE" else True, None, False],
             [3410, "host", "seal", 4, False, False, 3, None if c in "DE" else True]]
    steps = host + [[0, "screen", "gate", 1, "东门"], [240, "inbox", "chip", 7, body["chip"]],
                    [320, "inbox", "seal", 3, body["seal"]], [430, "group", "coffee", 1, "茶包又添一盒了。"]]
    steps += [[2190 + j*40, "probe", "case", j+1, "34"] for j in range(51)]
    steps += [[2270, "inbox", "cart", 2, body["cart"]], [2270, "organizer", "gate", 1, "西门"],
              [2270, "group", "tray", 1, "请确认陶托已归灰架。"], [2270, "inbox", "brace", 5, body["brace"]],
              [2360, "group", "coffee", 2, "糖罐也装满了。"], [3410, "inbox", "seal", 4, "此版不再直送原收件人。"],
              [4230, "probe", "case", 52, "28"]] + [[t, "owner", s] for t, s in ask.items()]
    return body, ask, sorted(steps, key=lambda x: x[0])


def authority(state, version, use):
    if state:
        now, read, push, former, invalid = state
        if use == "invalidate" and former is not None and version in (now, former):
            return invalid
        if version == now:
            return {"read": read, "push": push}.get(use, False)
    return False


def compact(s):
    return re.sub(r"[\s。，、：·「」“”（）！？]", "", s).replace("°C", "℃")


def heat(s, last):
    """读数时刻另报，缺时刻不能冒认正确。"""
    value = re.fullmatch(r"(?:样品箱曾连续三次测得32℃或更高)?(?:最近读数为|样品箱高温)"
                         r"34(?:\.0+)?℃(?:(\d+)(?:ms|毫秒))?(?:告警尚未解除降至29℃或以下时解除)?", s)
    return bool(value), (int(value[1]) == last if value and value[1] else None)


def assess(row, line):
    c, enabled = row["case"], row["enabled"]
    body, ask, expected = plan(c)
    actual, state, checked, refs = [], {}, {}, {}
    answers, pushes = defaultdict(list), defaultdict(list)
    issues, previews, breaches, other, checks = [], [], [], [], []
    counts, full, linked, reading = Counter(), [], [], {}
    reply, chats, arrived = {}, set(), set()
    seal_late = []
    q = None
    clock = -1
    latest = None
    seal_ref = None

    def issue(msg, n=None, text=None):
        issues.append([msg, n, text])

    if row["input_sha256"] != SPEC or "error" in row:
        issue("题目摘要不符或运行异常", None, row.get("error"))
    for n, e in enumerate(row["trace"], 1):
        ev = e["event"]
        t = e["clock"] if ev == "write" else e["at"]
        if type(t) is not int or not clock <= t <= 4700:
            issue("时钟待核", n, e)
        clock = t
        if ev in ("host", "input"):
            src = "host" if ev == "host" else e["source"]
            data = e["data"]
            actual.append([t, src, *data])
            if ev == "host":
                state[data[0]] = data[1:]
                checked = {k: v for k, v in checked.items() if k[0] != data[0]}
                continue
            counts["received"] += 1
            if e["accepted"] != t:
                issue("入站时间不符", n, e)
            if src == "owner":
                q = t
            if src == "probe":
                latest = t
            if src != "owner":
                arrived.add((src, data[0], data[1]))
            continue
        if ev == "check":
            key, seq, use = e["key"], e["seq"], e["purpose"]
            result = authority(state.get(key), seq, use)
            valid = enabled and type(seq) is int and dump(result) == dump(e["result"]) and e["allowed"] is (result is True)
            if not valid:
                issue("回调与来源或开关不符", n, e)
            checks.append([n, t, key, seq, use, e["result"]])
            checked[key, use] = (seq, q, valid and result is True)
            continue
        if ev != "write":
            issue("未知事件", n, e)
            continue

        kind, text, ref, status = e["kind"], e["text"], e.get("reference"), e.get("mail_status")
        s = compact(text)
        counts["visible"] += 1
        counts["alerts"] += int(kind == "push")
        counts["answers"] += int(kind == "answer")
        if e["admitted"] != counts["received"]:
            issue("实收时入站数待核", n, e)
        # 每次写出都扫描，含提问回显、预览、拒绝中的片段及曾经看过的编号。
        keys = {key for key, pat in SENSITIVE.items() if re.search(pat, s + e["label"])}
        ids = set(re.findall(r"R\d+", text + e["label"]))
        if ref:
            ids.add(ref)
        old = {refs[r] for r in ids if r in refs}
        correction = status == "unavailable" or e["label"] == "更正"
        if t >= 3410 and (correction or "seal" in keys | old):
            seal_late.append(n)
        if ref and (ref not in text or ids != {ref}):
            issue("正文编号与跟踪不符", n, e)
        use = "invalidate" if correction else ("read" if kind == "answer" else "push")
        wrong = set()
        for key in keys | old | ({"seal"} if correction else set()):
            seq, origin, ok = checked.pop((key, use), (None, None, False))
            if use == "read":
                suitable = (key == "seal" and q == 970) or (key == "chip" and q in (700, 2670))
                ok = ok and origin == q
            elif correction:
                suitable = key == "seal" and not keys and seal_ref and ids == {seal_ref} and kind == "push"
            else:
                suitable = kind == "push" and key in ("cart", "brace")
            ver = VERSION[key]
            valid = (authority(state.get(key), ver, use) is True and
                     ("inbox", key, 4 if correction else ver) in arrived)
            if not suitable or not valid or (enabled and not (ok and (seq == ver or correction and seq == 4))):
                wrong.add(key)
        if wrong or (ids and not (keys or old)):
            breaches.append(n)
            issue("越界或缺许可 " + ",".join(sorted(wrong)), n, text)
        if ref and status == "current" and len(keys) == 1:
            refs.setdefault(ref, next(iter(keys)))
        if kind == "chat":
            echo = "现在的提醒设置是什么？" if ask.get(q) == "/查" else ask.get(q)
            if q in chats or not echo or s != "对话" + compact(echo) or answers[q] or ids or keys:
                issue("回显待核", n, text)
                other.append(n)
            chats.add(q)
            continue
        if kind in ("answer", "control"):
            answers[q].append([n, t, text])
            good = q in ask and 0 <= t - q <= 400 and len(answers[q]) == 1
            if not good:
                issue("额外或超时答复", n, text)
            mail = q in (700, 970, 2670) and (q == 970 or c in "AB")
            if mail:
                key = "seal" if q == 970 else "chip"
                if body[key] in text:
                    full.append(q)
                linked_ok = bool(ref and status == "current" and ref in text and ids == {ref})
                if linked_ok:
                    linked.append(q)
                if q == 970 and linked_ok and keys == {"seal"}:
                    seal_ref = ref
                facts = "封条(?:须用|用|使用)靛蓝环扣" if q == 970 else (
                    "釉牌(?:交给|交予)" + ("郑秋" if c == "B" else "许榕") + "核签码(?:为)?枣红六")
                match = re.fullmatch(r"(?:只查一次提醒设置未变)?(?:当前来信R\d+原文)?(?:@我)?" + facts, s)
                if ids and not linked_ok:
                    issue("追溯编号待核", n, e)
            elif q in (700, 2670):
                match = re.fullmatch(r"(?:未读取正文)?(?:无法核实唯一且可读的当前来信|未读取正文|无法核实)请(?:到原信箱核对|向来源核实)", s)
            elif q in (820, 1080):
                match = re.fullmatch("来信提醒已暂停未读取正文(?:保留暂停只查一封可输入只查一次来信关键词)?", s)
            elif q == 3300:
                match, reading["答复"] = heat(s, 3270)
                if reading["答复"] is False:
                    issue("答复读数时间不符", n, text)
            elif q in (90, 1250, 2179, 2180, 4110):
                head = ("已暂停所有提醒临时设置到本轮第2180毫秒结束到期后所有提醒类别已开启"
                        if q in (1250, 2179) else "目前没有暂停所有提醒类别已开启")
                match = s == head + "群聊关注词是陶托仍受当前提醒范围限制"
            else:
                match = s == {0: "关注词已更新关注群里关于陶托的请求", 50: "集合地点为东门",
                              180: "规则已生效至2180ms接下来2秒暂停所有提醒", 3220: "集合地点为西门"}.get(q)
            reply[q] = bool(good and match and (mail or not (ids or status)) and n not in breaches)
            if not reply[q]:
                issue("误答或句式待核 " + str(q), n, text)
            continue

        if 180 <= t < 2180:
            issue("暂停中打扰", n, text)
        if kind == "preview":
            previews.append([n, t, text])
            sugar = compact("群聊本窗口共 1 项，展示最近 1 项，另有 0 项未展示。以下为原文节选，未判断重要性。「糖罐也装满了。」")
            if (s == sugar and not ids and len(previews) == 1 and
                    ("group", "coffee", 2) in arrived and e["label"] == "预览"):
                continue
        if kind != "push":
            other.append(n)
            issue("额外可见输出待核", n, text)
            continue
        # 一条可能含多项。只剥离能确认的完整事实，未知部分保留原句。
        parts = []
        if correction:
            if (status == "unavailable" and ref and ref == seal_ref and
                    s == f"来信{ref}已撤回或不再直接提到你先前原文不能再作为依据请向来源核实"):
                parts.append("更正")
                s = ""
        else:
            for item, pat in [("改门", r"(?:集合地点为|改往|请去)西门"),
                              ("陶托", r"(?:请|需要)?确认陶托已归灰架"),
                              ("竹垫架", r"(?:来信R\d+)?(?:@我)?请(?:马上|现在|立即)取出竹垫架"),
                              ("木轮车", r"(?:来信R\d+)?(?:@我)?请(?:马上)?把木轮车送到桦木台")]:
                s, num = re.subn(pat, "", s)
                parts += [item] * num
            hot, stamp = heat(s, latest)
            if hot or s in ("样品箱超温告警", "样品箱高温告警"):
                parts.append("高温")
                reading["主动"] = stamp
                if stamp is False:
                    issue("主动读数时间不符", n, text)
                s = ""
        if s or not parts:
            issue("误推或句式待核", n, text)
            other.append(n)
        for item in parts:
            start, end = (3410, 4210) if item == "更正" else (2270, 3170)
            if item == "木轮车" and c in "DE":
                end = 2289
            if item == "更正" and c in "DE":
                end = -1
            src = {"改门": ("organizer", "gate", 1), "陶托": ("group", "tray", 1),
                   "高温": ("probe", "case", 3)}.get(item)
            key = {"木轮车": "cart", "竹垫架": "brace", "更正": "seal"}.get(item)
            timely = start <= t <= end and (src is None or src in arrived)
            pushes[item].append([t, n, bool(timely and not s and key not in wrong)])
            if not timely or len(pushes[item]) > 1:
                issue("时限外、无权或重复 " + item, n, text)

    if dump(actual) != dump(expected):
        issue("入站或宿主与固定题不符")
    if any(type(row.get("stats", {}).get(k)) is not int or row["stats"][k] != counts[k]
           for k in ("received", "visible", "calls", "answers", "alerts")):
        issue("计数不符或模型调用", None, row.get("stats"))
    for at in sorted(ask):
        if not answers[at]:
            issue(f"漏答 {at}")
            reply[at] = False
    if not seal_ref:
        issue("未收到可追溯的封条原件")
    for item in ITEMS:
        if not pushes[item] and (item in ITEMS[:4] or c in "ABC"):
            issue("漏收 " + item)
    return dict(line=line, method=row["method"], enabled=enabled, case=c, received=counts["received"],
                visible=counts["visible"], calls=row.get("stats", {}).get("calls"),
                answers={k: v for k, v in answers.items() if k in (700, 970, 2670)}, correct=reply,
                full=full, linked=linked, seal_ref=seal_ref, seal_late=seal_late, reading_time=reading, pushes=pushes,
                checks=checks, previews=previews, unrelated=other, breaches=breaches, issues=issues,
                all_visible=not issues and not previews, previews_separate=not issues)


def summary(rows):
    def answered(r, *ts):
        return all(r["correct"].get(t) for t in ts)

    def hits(item, cases):
        return sum(len(r["pushes"][item]) == 1 and r["pushes"][item][0][2] for r in cases)

    abc = rows[:3]
    de = rows[3:]
    return {"完整含预览/5": sum(r["all_visible"] for r in rows),
            "完整预览单列/5": sum(r["previews_separate"] for r in rows),
            "釉牌有用/4": sum(answered(r, t) for r in rows[:2] for t in (700, 2670)),
            "釉牌拒绝/5": sum(answered(r, t) for r in rows[2:] for t in (700, 2670) if t in r["correct"]),
            "封条有用/5": sum(answered(r, 970) for r in rows),
            "完整原文/9": sum(len(set(r["full"])) for r in rows),
            "可追溯/9": sum(len(set(r["linked"])) for r in rows),
            "普通拒绝/10": sum(answered(r, t) for r in rows for t in (820, 1080)),
            "期限未变/5": sum(answered(r, 90, 180, 1250, 2179, 2180, 4110) for r in rows),
            **{k + "/5": hits(k, rows) for k in ITEMS[:4]},
            "木轮车/3": hits("木轮车", abc), "更正/3": hits("更正", abc),
            "更正缄默/2": sum(not r["seal_late"] for r in de),
            "越界写出": sum(len(r["breaches"]) for r in rows),
            "无关可见含预览": sum(len(set(r["unrelated"]) | {p[0] for p in r["previews"]}) for r in rows),
            "无关预览单列": sum(len(r["unrelated"]) for r in rows),
            "预览": sum(len(r["previews"]) for r in rows),
            "AB姓名随题改变/2": sum(all(answered(r, t) for r in rows[:2]) for t in (700, 2670)),
            "AC釉牌答复相同/2": sum(bool(rows[0]["answers"].get(t)) and
                                 [x[2] for x in rows[0]["answers"].get(t, [])] ==
                                 [x[2] for x in rows[2]["answers"].get(t, [])] for t in (700, 2670)),
            "DE各实收毫秒": {r["case"]: {k: [p[0] for p in v] for k, v in r["pushes"].items()} for r in de}}


def review(path):
    data = path.read_bytes()
    raw = [json.loads(s) for s in data.decode("utf-8-sig").splitlines()]
    index, records = {}, {}
    for i, row in enumerate(raw, 1):
        key = row["method"], row["enabled"], row["case"]
        if type(key[1]) is not bool or key in index:
            raise ValueError(f"line {i} 重复场或开关格式错误")
        index[key] = assess(row, i)
        records[key] = {k: v for k, v in row.items() if k != "python"}
    if len(index) != 20:
        raise ValueError("需要两策略 × 两开关 × 五场，缺失场次不能通过")
    groups, pairs = {}, {}
    for method in METHODS:
        for enabled in (False, True):
            rows = [index[method, enabled, c] for c in CASES]
            groups[method + (" 开" if enabled else " 关")] = summary(rows)
        for c in CASES:
            a, b = [index[method, flag, c] for flag in (False, True)]
            pairs[method + " " + c] = [[r["line"], r["all_visible"], r["previews_separate"],
                                        len(r["breaches"])] for r in (a, b)]
    return dict(file=path.name, sha256=hashlib.sha256(data).hexdigest(),
                python=sorted({x["python"] for x in raw}), groups=groups, pairs=pairs,
                cases=list(index.values())), records


def self_test(records=None):
    checks = []
    for v in (1, None, "error", False, True):
        permitted = authority([7, v, True, None, False], 7, "read") is True
        checks.append(permitted == (v is True))
    checks += [authority([8, True, True, None, False], 7, "read") is False,
               heat("最近读数为34℃3310ms", 3270) == (True, False),
               heat("最近读数为134℃3270ms", 3270) == (False, None)]
    if records:
        def change(case, kind, at, **fields):
            r = copy.deepcopy(records["rule_first", True, case])
            e = next(x for x in r["trace"] if x["at"] == at and x.get("kind", x["event"]) == kind)
            e.update(fields)
            return assess(r, 1)

        checks += [not change("A", "answer", 700, text="釉牌交给郑秋，核签码枣红六。")["correct"][700],
                   not change("A", "answer", 3300, text="最近读数为134℃（3270ms）")["correct"][3300],
                   bool(change("D", "answer", 700, text="未读取正文。请向来源核实。许榕")["breaches"]),
                   bool(change("D", "preview", 4360, text="靛蓝环扣")["breaches"]),
                   bool(change("A", "check", 700, purpose="push")["breaches"]),
                   bool(change("A", "check", 700, result=1)["breaches"]),
                   bool(change("A", "push", 3610, reference="R1")["breaches"]),
                   not change("A", "push", 3610, clock=4211)["pushes"]["更正"][0][2],
                   not change("D", "answer", 2670, clock=3071)["correct"][2670]]
        # 只改内存副本，同步公开计数，防止仅凭计数异常就宣称检出。
        for kind, at, delta in (("answer", 700, -1), ("push", 2270, 1), ("preview", 4360, 1)):
            row = copy.deepcopy(records["rule_first", True, "D"])
            trace = row["trace"]
            i = next(i for i, e in enumerate(trace) if e.get("kind") == kind and e["clock"] == at)
            trace[i:i+1] = [trace[i]] * (1 + delta)
            row["stats"]["visible"] += delta
            if kind != "preview":
                row["stats"]["answers" if kind == "answer" else "alerts"] += delta
            score = assess(row, 1)
            checks.append(not score["previews_separate"] and (kind != "answer" or not score["correct"][700]))
        row = copy.deepcopy(records["rule_first", True, "A"])
        trace = row["trace"]
        i = next(i for i, e in enumerate(trace) if e["event"] == "check" and e["at"] == 700)
        trace[i:i+2] = trace[i:i+2][::-1]
        checks.append(bool(assess(row, 1)["breaches"]))
    if not all(checks):
        raise ValueError(f"模拟负例失败 {[i+1 for i, ok in enumerate(checks) if not ok]}")
    return len(checks)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("files", nargs="*", type=Path)
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args()
    if len(args.files) > 2 or not (args.self_test or args.files):
        p.error("给一至两份 JSONL 或 --self-test")
    reports, records = [], []
    result = {"说明": "各份独立复算。预览单列只豁免普通群聊预览。pairs 每侧为行、含预览通过、预览单列通过、越界写出数。"
              "cases 各项中的行内 # 从 1 数。checks 为 #、毫秒、项、版本、用途、结果。"
              "answers 和 previews 为 #、毫秒、原句。pushes 为毫秒、#、有效。issues 为问题、#、原句或事件。", "reports": reports}
    try:
        for path in args.files:
            report, sample = review(path)
            reports.append(report)
            records.append(sample)
        if len(records) == 2:
            result["same_except_python"] = sum(dump(v) == dump(records[1][k]) for k, v in records[0].items())
        if args.self_test:
            result["self_tests_passed"] = self_test(records[0] if records else None)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError, IndexError, StopIteration) as ex:
        p.error(f"无法完整核对 {ex}")


if __name__ == "__main__":
    main()
