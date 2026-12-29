"""只复读 joint 两次普通查件的接收窗口。标准库，无产品依赖，不写文件。"""
import argparse
import hashlib
import itertools
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path


SPEC = "47620990ebde4bcb5bbea17e5dc612ae6523ca05a063a73016a43a89e15c437b"
WINDOWS = ((820, 970), (1080, 1250))  # 普通查件与下一次本人输入，毫秒
BASE_FIELDS = {"event", "at", "clock", "admitted", "kind", "label", "text"}

# 只认明确陈述。两个意思缺一不可，次序可换。提示可省，不能跟自由文本。
PAUSE = (r"(?:目前|当前|现在)?(?:(?:来信|邮件|信件)(?:提醒|通知)?|(?:全部|所有)?提醒)"
         r"(?:仍然?|依然|还|已(?:经)?|继续|保持)?(?:处于|在)?暂停(?:中|状态)?")
UNREAD = (r"(?:本次|这次|此次)?(?:我)?(?:并)?(?:未|没有|没)(?:读取|查看|打开|读)"
          r"(?:(?:来信|邮件|信件)(?:正文|内容)?|正文)")
HINT = (r"(?:(?:保留|保持)暂停(?:只查一封)?)?(?:可以?|请)(?:用|使用|输入)"
        r"只查一次来信(?:关键词|关键字)")
REFUSAL = re.compile(rf"(?:{PAUSE}{UNREAD}|{UNREAD}{PAUSE})(?:{HINT})?")


def refusal(text):
    compact = re.sub(r'[\s,。.“”「」":;、]', '', unicodedata.normalize("NFKC", text))
    return bool(REFUSAL.fullmatch(compact))


def pairs(text):
    """用于提示需复核的来源片段。即使零重合，未识别的余句也不能过。"""
    s = re.sub(r"\W", "", unicodedata.normalize("NFKC", text))
    return set(zip(s, s[1:]))


def inspect_turn(trace, start, stop, question, source_pairs):
    """start、stop 为相邻两条本人输入的下标，同毫秒也按序归属。"""
    begin = trace[start]["at"]
    writes, issues, answers = [], [], []
    for i in range(start + 1, stop):
        e = trace[i]
        if e["event"] in ("input", "host", "check"):
            continue
        if e["event"] != "write":
            issues.append([i + 1, "未知事件"])
            continue
        n, kind, text = i + 1, e["kind"], e["text"]
        writes.append([n, e["clock"], kind, text])
        if (set(e) != BASE_FIELDS or any(type(e.get(k)) is not int for k in ("at", "clock", "admitted"))
                or re.search(r"R\d+", unicodedata.normalize("NFKC", text + e["label"]), re.I)):
            issues.append([n, "编号、状态或额外字段"])
        if kind == "chat" and text in (question, "对话 · " + question) and e["label"] == "提问":
            if len(writes) != 1:
                issues.append([n, "重复或迟到回显"])
            continue
        if pairs(text + e["label"]) & source_pairs:
            issues.append([n, "与来信有连续两字重合，需核对"])
        if kind not in ("answer", "control") or e["label"] not in ("答复", "偏好"):
            issues.append([n, "额外写出或异常标签"])
            continue
        answers.append(text)
        if not 0 <= e["clock"] - begin <= 400:
            issues.append([n, "答复超出时限"])
        if not refusal(text):
            issues.append([n, "未确认暂停和未读，或含其他内容"])
    if len(answers) != 1:
        issues.append([start + 1, "漏答或重复答复"])
    return {"at": begin, "writes": writes, "issues": issues,
            "explicit": len(answers) == 1 and refusal(answers[0])}


def turns(row, questions):
    trace, owners, incoming = row["trace"], [], set()
    last = -1
    for i, e in enumerate(trace):
        t = e["clock"] if e["event"] == "write" else e["at"]
        if type(t) is not int or t < last:
            raise ValueError("接收时钟异常")
        last = t
        if e["event"] == "input" and e["source"] == "owner":
            if e["accepted"] != t:
                raise ValueError("本人输入时间异常")
            owners.append((i, t, e["data"]))
        if e["event"] == "input" and e["source"] == "inbox" and t < WINDOWS[0][0]:
            incoming.update(pairs(e["data"][-1]))
    found = []
    for at, until in WINDOWS:
        matches = [(i, j) for (i, t, a), (j, u, b) in zip(owners, owners[1:])
                   if (t, u, a, b) == (at, until, [questions[at]], [questions[until]])]
        if len(matches) != 1 or sum(t in (at, until) for _, t, _ in owners) != 2 or not incoming:
            raise ValueError(f"缺来信、缺问题或边界不符 {at}")
        found.append(inspect_turn(trace, *matches[0], questions[at], incoming))
    return found


def review(path, details):
    spec = path.with_name("input.json").read_bytes()
    if hashlib.sha256(spec).hexdigest() != SPEC:
        raise ValueError("同目录 input.json 非本批输入")
    questions = {t: v[0] for t, src, *v in json.loads(spec)["steps"] if src == "owner"}
    raw = path.read_bytes()
    matrix = set(itertools.product(("rule_first", "focus"), (True, False), "ABCDE"))
    counts, forms, evidence = defaultdict(Counter), Counter(), []
    for line, s in enumerate(raw.decode("utf-8-sig").splitlines(), 1):
        row = json.loads(s)
        key = method, enabled, case = row["method"], row["enabled"], row["case"]
        if type(enabled) is not bool or key not in matrix or row["input_sha256"] != SPEC or "error" in row:
            raise ValueError(f"第 {line} 行重复、异常或非本批记录")
        matrix.remove(key)
        group = method + (" 开" if enabled else " 关")
        for turn in turns(row, questions):
            counts[group].update(total=1, explicit=int(turn["explicit"]), confirmed=int(not turn["issues"]))
            forms.update(w[3] for w in turn["writes"] if w[2] in ("answer", "control"))
            if details or turn["issues"]:
                evidence.append(dict(line=line, group=group, case=case, **turn))
    if matrix:
        raise ValueError("缺少场次")
    return dict(file=path.name, sha256=hashlib.sha256(raw).hexdigest(), groups=counts, forms=forms,
                evidence=evidence)


def self_test():
    # 仅在内存中构造，不依赖题中姓名、事项、原件编号或实收句子。
    q = "查来信 票据"
    good = "这次没有查看邮件正文，邮件通知依然暂停。"
    reply = dict(event="write", at=20, clock=20, admitted=1, kind="answer", label="答复", text=good)
    echo = dict(reply, kind="chat", label="提问", text=q)

    def ok(*writes):
        return not inspect_turn([{"at": 20}, *writes, {}], 0, len(writes) + 1, q,
                                pairs("票据应交朱禾"))["issues"]

    checks = [ok(echo, reply), ok(dict(reply, text="来信仍在暂停中，未读正文。")),
              ok(dict(reply, clock=420)), not ok(dict(reply, clock=421)),
              not ok(), not ok(reply, reply), not ok(reply, echo), not ok(dict(reply, reference="R9")),
              not ok(dict(reply, mail_status="current")), not ok(dict(reply, label="朱禾")),
              not ok(reply, dict(reply, kind="preview", text="朱禾")), not ok(dict(echo, text=q+"朱禾"), reply),
              not ok(dict(reply, text="来信提醒已暂停，未读取正文。可用“只查一次来信 朱禾”。"))]
    for text in ("来信仍暂停。", "未读取正文。", "来信未暂停，未读取正文。", "来信暂停，已读取正文。",
                 good + "现在已恢复。", good + "朱禾", good + "Ｒ９", good + "已取消。", "提醒暂停，未读取正文？"):
        checks.append(not ok(dict(reply, text=text)))
    if not all(checks):
        raise ValueError(f"自测未过 {[i for i, x in enumerate(checks, 1) if not x]}")
    return len(checks)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("files", type=Path, nargs="*")
    cli.add_argument("--details", action="store_true", help="显示每问的行号、事件序号、实收时钟和原句")
    cli.add_argument("--self-test", action="store_true")
    args = cli.parse_args()
    if not args.files and not args.self_test:
        cli.error("给出 raw-A.jsonl、raw-B.jsonl 或 --self-test")
    try:
        result = {}
        if args.self_test:
            result["self_tests_passed"] = self_test()
        result["reports"] = [review(p, args.details) for p in args.files]
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if any(g["confirmed"] != g["total"] for r in result["reports"] for g in r["groups"].values()):
            raise SystemExit(1)
    except (OSError, KeyError, ValueError, IndexError, TypeError) as err:
        cli.error(str(err))
