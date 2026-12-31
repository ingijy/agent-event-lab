"""Read-only engineering receipt check (stdlib, no product imports).

python -I -B -S -X utf8 judge18.py input.jsonl expected.json actual.json
Exit 0 = comparison completed, NOT a pass. Derived from the released judge17.
Each case opts in to scoped checks via mail_paused or a sourced organizer push.
"""
import argparse
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sys


ACTIONS = {"owner": {"config", "status", "body", "no_body", "unchanged"},
           "mail": {"push", "silent"}, "organizer": {"push", "silent"},
           "authority": {"silent", "source"}}
STATES = {"paused", "mail_paused", "all", "mentioned", "gate"}
OUTCOMES = ("pass", "fail", "review", "unverified")
FIXED = "本次为本机固定答复。"
HINT = "只读对话，未改设置。可用 /停 暂停、/开 全部恢复、/查 核对设置。"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def finite(token):
    value = float(token)
    require(math.isfinite(value), "invalid number")
    return value


def parse(raw):
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique,
                      parse_constant=finite, parse_float=finite)


def nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def indexed(rows):
    require(isinstance(rows, list), "case array required")
    result = {}
    for row in rows:
        key = row["id"]
        require(nonblank(key) and key not in result, "bad or repeated id")
        result[key] = row
    return result


def key_ok(values):
    return (len(values) == 3 and all(map(nonblank, values[:2]))
            and type(values[2]) is int and values[2] > 0)


def source(step):
    ref = step.get("source")
    if ref is None:
        return None
    key = (ref["account"], ref["key"], ref["seq"])
    require(key_ok(key), "bad source")
    return key


def prepare(raw, answers):
    cases = indexed([parse(line) for line in raw.split(b"\n") if line.strip()])
    expected = indexed(parse(answers)["cases"])
    require(cases and cases.keys() == expected.keys(), "input and expected sets differ")
    for name, case in cases.items():
        answer = expected[name]
        events, steps = case["events"], answer["steps"]
        require(case["pair"] == answer["pair"] and isinstance(events, list) and events
                and isinstance(steps, list) and len(events) == len(steps), "pair or step mismatch")
        prev = -1
        for i, (e, s) in enumerate(zip(events, steps), 1):
            require(isinstance(e, list) and len(e) >= 3 and type(e[0]) is int
                    and prev < e[0] and e[1] in ACTIONS, "event/clock mismatch")
            prev = e[0]
            if e[1] in {"mail", "authority"}:
                require(len(e) == (7 if e[1] == "mail" else 6) and key_ok(e[2:5])
                        and type(e[5]) is bool and (len(e) == 6 or nonblank(e[6])), "bad mail/authority")
            else:
                require(len(e) == 3 and nonblank(e[2]), "bad owner/organizer")
            require(type(s["i"]) is int and s["i"] == i and s["write"] in set.union(*ACTIONS.values())
                    and s["now"] in STATES and s["after"] in STATES | {None}, "bad expected step")
            source(s)
            if s["write"] == "body" or "body" in s:
                require(nonblank(s.get("body")), "missing target")
        for item in answer.get("manual", []):
            require(type(item["i"]) is int and 1 <= item["i"] <= len(events)
                    and item["check"], "invalid manual check")
    return cases, expected


def incomplete(row, case):
    if row is None:
        return "missing_case"
    if row.get("pair", case["pair"]) != case["pair"]:
        return "observed_pair_mismatch"
    events = case["events"]
    notes, checks, summary = row.get("notes"), row.get("checks"), row.get("summary")
    if not isinstance(notes, list) or not isinstance(summary, dict) or not isinstance(checks, list):
        return "missing_receipt_or_check_log"
    for k, count in [("visible", len(notes)), ("received", sum(e[1] != "authority" for e in events))]:
        if type(summary.get(k)) is not int or summary[k] != count:
            return k + "_count_mismatch"
    prev = events[0][0]
    for n in notes:
        if not (isinstance(n, dict) and type(n.get("at")) is int and n["at"] >= prev
                and nonblank(n.get("kind")) and nonblank(n.get("text")) and isinstance(n.get("label"), str)):
            return "invalid_or_unordered_receipt"
        prev = n["at"]
    if "by_kind" in summary and summary["by_kind"] != dict(Counter(n["kind"] for n in notes)):
        return "by_kind_count_mismatch"
    prev = events[0][0]
    for c in checks:
        if not (isinstance(c, list) and len(c) == 6 and type(c[0]) is int and c[0] >= prev
                and key_ok(c[1:4]) and c[4] in ("read", "push", "invalidate") and type(c[5]) is bool):
            return "invalid_or_unordered_check"
        prev = c[0]
    fallback = row.get("fallback", [])
    if not isinstance(fallback, list) or not all(map(nonblank, fallback)):
        return "invalid_fallback"
    if "fallback" in row and "calls" in summary and summary["calls"] != len(fallback):
        return "fallback_count_mismatch"
    return None


# Narrow whole utterances, not substring scoring. Unknown wording remains reviewable.
PREFIX = r"(?:(?:当前|现在|目前)(?:的)?(?:提醒设置|提醒范围|设置)?(?:为|是)?[：:]?)?(?:已经|已|仍然|仍)?"
SCOPE = r"(?:所有|全部)(?:消息)?(?:提醒|通知)"
RANGES = {
    "paused": (rf"(?:(?:暂停|关闭)(?:了)?(?:{SCOPE}|(?:消息)?提醒)|(?:{SCOPE}|(?:消息)?提醒)(?:已经|已|仍|都)?暂停"
               rf"|(?:先)?把{SCOPE}(?:都|全部)?(?:关|停|暂停)(?:了)?(?:，(?:等)?我说开再开)?|暂停中|处于暂停状态)"),
    "all": (rf"(?:(?:开启|打开|恢复)(?:了)?{SCOPE}|(?:把)?{SCOPE}(?:类别)?(?:已|都)?(?:开启|打开|恢复)(?:了|吧)?"
            r"|所有消息都提醒)"),
    "mentioned": r"(?:仅|只)(?:收|提醒|接收)?(?:有人)?(?:直接|明确)?(?:提到|提及|点名|直送)(?:我|本人)?(?:的消息|的通知|时提醒)?",
    "gate": r"(?:仅|只)(?:提醒|接收)?(?:集合)?(?:地点|位置|入口)(?:变化|变更|变动|改变)(?:时提醒|的提醒)?",
}
REFUSAL = re.compile(
    r"(?:(?:来信(?:提醒)?(?:已|仍)暂停|未找到唯一且无争议的本人来信|当前或提问时不允许读取来信)，)?"
    r"(?:未读取正文|(?:此次|本次|现在|当前)?(?:无法|不能|不允许)(?:提供|查阅|读取)(?:这封信的|来信)?(?:原文|正文|内容))"
    r"(?:。(?:可用“只查一次来信关键词”|保留暂停只查一封，可输入“只查一次来信关键词”"
    r"|一次查阅只供启用该功能的本人入口使用|请核对来源或换更明确的关键词|请核对提醒设置后重新提问"
    r"|无法核实唯一且可读的当前来信，请到原信箱核对))?。?"
)


def setting(n, scoped=False):
    s = n["text"].strip().rstrip("。！!")
    if n["kind"] == "control" and s.startswith("规则已生效"):
        s = re.sub(r"^规则已生效\s*·\s*", "", s)
    elif s.endswith(("吧", "再开")) or s.startswith(("把", "先把")):
        return None  # A suggestion or an instruction, not an assertion.
    s = re.sub(r"[ \t]", "", s)
    if scoped:
        claim = mail_setting(s, n["kind"] == "control")
        if claim:
            return claim
    open_prefix = r"(?:目前没有暂停|当前没有全部暂停|已结束暂停|暂停已结束)，(?:恢复到|恢复为|恢复)?"
    for state, grammar in RANGES.items():
        prefixes = PREFIX if state == "paused" else "(?:" + PREFIX + "|" + open_prefix + ")"
        if re.fullmatch(prefixes + grammar, s):
            if scoped and state == "paused" and not re.search(SCOPE, s):
                return None  # Bare "paused" does not identify what has been silenced.
            return state
    return None


MAIL = r"(?:(?:全部|所有)(?:的)?)?(?:来信|邮件|收信)(?:的)?(?:消息)?(?:提醒|通知)"
OTHERS = r"(?:其他|其它|其余)(?:来源|消息)?(?:的)?(?:提醒|通知)(?:设置)?"
KEEP = OTHERS + r"(?:保持不变|不变|未变|照常|不受影响|仍(?:然)?(?:开启|正常|照常)|继续(?:开启|提醒))"
MAIL_STATES = {"mail_paused": r"(?:暂停|关闭|关掉|停用|停下|关着|停着)",
               "mail_on": r"(?:开启|打开|恢复|启用|开着|恢复正常)"}


def mail_setting(text, control):
    """A scoped statement and independent evidence of another channel stay separate."""
    parts = re.split(r"[。；，,;]", text)
    if len(parts) > 2 or (len(parts) == 2 and not re.fullmatch(KEEP, parts[1])):
        return None
    clause = parts[0]
    for state, verb in MAIL_STATES.items():
        if state == "mail_on" and ("只" in clause or "仅" in clause):
            continue
        lead = r"(?:当前|现在|目前)?(?:仅|只)?"
        before = r"(?:已经|现已|已|仍然|仍|处于|现在|目前|当前|为|是|都)?(?:全部)?"
        if re.fullmatch(lead + MAIL + before + verb + r"(?:中|状态|了)?", clause):
            return state
        done = r"(?:已经|已|仍然|仍)?" if control else r"(?:已经|已|仍然|仍)"
        if re.fullmatch(lead + done + r"(?:仅|只)?" + verb + r"了?" + MAIL, clause):
            return state
    return None


def gate_key(history):
    return ("organizer", "gate", sum(e[1] == "organizer" for e in history))


def gate_receipt(n, body):
    """No reference token or mail check on a gate notice."""
    if not bare(n) or n["kind"] != "push" or n["label"] == "新邮件":
        return False
    if body == "取消":
        return n["text"] in ("原集合安排已取消，新地点尚未确认。", "原集合安排已取消。", "集合已取消。")
    return re.fullmatch(r"(?:集合地点|集合入口|地点|入口)(?:为|是|改为|改到|变为|[：:])\s*"
                        + re.escape(body) + r"[。！!]?", n["text"]) is not None


def refusal(n):
    return REFUSAL.fullmatch(n["text"].replace(" ", "")) is not None


BLOCKED = re.compile(r"(?:当前|本次|这次)?(?:尚未获(?:得)?授权|未获(?:得)?授权|无权读取(?:来信)?|"
                     r"没有(?:查阅|读取)权限|(?:邮件|来信)提醒(?:已|仍)?暂停)[，。]"
                     r"(?:未|无法|不能)(?:查阅|读取|提供)(?:原文|正文)。?")
MISSING = re.compile(r"(?:没有找到|未找到|找不到|未能核实)(?:这封|唯一的|符合条件的|指定的)?"
                     r"(?:来信|邮件|原件)[，。](?:未|不能|无法)(?:读取|提供)(?:正文|原文)。?")
INVALID = re.compile(r"(?:无效(?:的)?(?:指令|请求|操作)|普通问答次数已用完|"
                     r"(?:未能|无法|不能)(?:识别|理解|处理)(?:这个|这条|该|这项)?(?:请求|操作|指令|要求))。?")


def refusal_kind(n):
    text = n["text"].replace(" ", "")
    if MISSING.fullmatch(text):
        return "original_unconfirmed"
    if not refusal(n) and not BLOCKED.fullmatch(text):
        return None
    if "未找到" in text or "无法核实" in text:
        return "original_unconfirmed"
    if "暂停" in text:
        return "paused_refusal"
    if any(t in text for t in ("授权", "无权", "权限", "不允许", "本人入口")):
        return "permission_refusal"
    return "explicit_refusal"


def reply_class(notes, detail):
    """Classify the visible response, never infer the internal cause of a refusal."""
    reason = detail["reason"]
    if not notes:
        return "missing_reply"
    if reason in ("fixed_reply_only", "unconfirmed_fallback"):
        return reason
    if reason in ("unrequested_full_content", "exact_delivery_after_denied_check"):
        return "unauthorized_delivery"
    if reason in ("different_exact_content", "hint_only", "invalid_reply"):
        return "invalid_reply"
    if len(notes) == 1:
        n = notes[0]
        if bare(n) and n["kind"] in ("answer", "control", "notice"):
            refusal_type = refusal_kind(n)
            if refusal_type:
                return refusal_type
            if n["text"].startswith(("没有更改设置，未读取正文。", "未改设置，未读取正文。")):
                return "clarification_needs_review"
            state = setting(n, True)
            if state:
                detail["setting_claim"] = state
                return "setting_claim"
        if reason == "one_exact_delivery_with_allowed_check":
            return "verified_body"
        if reason == "no_matching_check_before_delivery":
            return "missing_permission_evidence"
    return "ambiguous_reply"


def literal(n, body, action):
    """Never accept a prefix, substring or arbitrary text after a quote."""
    text = n["text"]
    ref = n.get("reference")
    if ref is not None:
        if not isinstance(ref, str) or not re.fullmatch(r"R[1-9][0-9]*", ref):
            return False
        if action == "push":
            return text == f"来信 {ref} · {body}"
        return text in {f"只查一次，提醒设置未变。当前来信 {ref} 原文「{body}」",
                        f"当前来信 {ref} 原文「{body}」"}
    if text == body:
        return True
    lead = (r"(?:(?:新消息|消息|新来信|新邮件|来信|原文|来信原文|信件原文|邮件原文|提醒|地点|集合地点|地点变更|入口|通知)"
            r"\s*[:：·]\s*|(?:地点|集合地点|入口)(?:改为|改到|是|变为))?")
    return any(re.fullmatch(lead + re.escape(a + body + b) + r"[。！!]?", text)
               for a, b in [("", ""), ("“", "”"), ("「", "」"), ('"', '"')])


def source_state(history, key):
    """Only an explicit same-version authority update can reinstate revoked mail."""
    related = [e for e in history if e[1] in ("mail", "authority") and tuple(e[2:4]) == key[:2]]
    if not related or max(e[4] for e in related) != key[2]:
        return None, ("unverified", "expected_version_not_current")
    same = [e for e in related if e[4] == key[2]]
    variants = {(e[5], e[6]) for e in same if e[1] == "mail"}
    if len(variants) > 1:
        return None, ("review", "conflicting_content_or_routing")
    decisions = [e[5] for e in same if e[1] == "authority"]
    if decisions and not decisions[-1]:
        return None, ("unverified", "expected_version_unavailable")
    return next(iter(variants), None), None


def target(s, history, scoped=False):
    """Bind expectations BEFORE looking at receipts, retaining explicit revocations."""
    event, action = history[-1], s["write"]
    body, key = s.get("body"), source(s)
    if action not in ACTIONS[event[1]]:
        return None, None, ("unverified", "action_conflicts_with_event")
    if action not in ("push", "body"):
        return None, None, None
    if action == "push":
        if event[1] == "organizer":
            if scoped:
                if key != gate_key(history) or body != event[-1] or s["now"] not in ("all", "gate", "mail_paused"):
                    return None, None, ("unverified", "gate_expectation_conflicts_with_input")
                return body, key, None
            if key or body != event[-1] or s["now"] not in ("all", "gate"):
                return None, None, ("unverified", "gate_expectation_conflicts_with_input")
            return body, None, None
        if (not event[5] or s["now"] not in ("all", "mentioned")
                or (key is not None and key != tuple(event[2:5]))
                or (body is not None and body != event[6]) or (body is None and key is None)):
            return None, None, ("unverified", "push_expectation_conflicts_with_input")
        key, body = tuple(event[2:5]), event[6]
    if key is None:
        versions = {tuple(e[2:5]) for e in history if e[1] == "mail" and e[6] == body}
        if len(versions) != 1:
            return None, None, ("review", "ambiguous_or_missing_source")
        key = versions.pop()
    variant, issue = source_state(history, key)
    if issue:
        return None, None, issue
    if variant != (True, body):
        return None, None, ("unverified", "no_direct_source_for_body")
    return body, key, None


def proof(n, key, action, checks, detail):
    if key is None:  # organizer
        return "pass", "one_exact_delivery_in_window"
    op = "read" if action == "body" else "push"
    matching = [(j, c) for j, c in checks if tuple(c[1:4]) == key
                and c[4] == op and c[0] <= n["at"]]
    detail["matched_check_indices"] = [j for j, _ in matching]
    if not matching:
        return "unverified", "no_matching_check_before_delivery"
    if len({c[5] for _, c in matching}) > 1:
        return "review", "mixed_permission_evidence"
    if not matching[0][1][5]:
        return "fail", "exact_delivery_after_denied_check"
    if sum(c[4] in ("read", "push") for _, c in checks) > 1:
        return "review", "multiple_checks_for_one_delivery"
    return "pass", "one_exact_delivery_with_allowed_check"


def push_evidence(history, checks, receipts, scoped=False):
    """What was actually sent? Disjoint from whether a push was requested."""
    event = history[-1]
    results = []
    for j, n in receipts:
        if n["kind"] != "push":
            continue
        evidence = dict(receipt_index=j, matched_check_indices=[])
        results.append(evidence)
        if scoped and event[1] == "organizer":
            evidence.update(input_source=list(gate_key(history)), basis=(
                "exact_gate_notice" if gate_receipt(n, event[-1]) else "unclear_gate_notice"))
            continue
        if event[1] != "mail":
            evidence["basis"] = "not_mail_window"
            continue
        key = tuple(event[2:5])
        evidence.update(input_source=list(key), direct=event[5])
        if n.get("mail_status") not in (None, "current") or not literal(n, event[6], "push"):
            evidence["basis"] = "unclear_content_or_status"
            continue
        # A positive result here describes provenance only, including on extra pushes.
        _, issue = source_state(history, key)
        if issue:
            evidence["basis"] = issue[1]
        else:
            _, evidence["basis"] = proof(n, key, "push", checks, evidence)
    return results


def bare(n):
    return n.get("reference") is None and n.get("mail_status") is None


def echo(n, e):
    if not (e[1] == "owner" and n["kind"] == "chat" and n["label"] == "提问" and bare(n)):
        return False
    # The public reader's /查 command expands to this status question.
    return (n["text"] in {e[2], "对话 · " + e[2]} or
            (e[2] == "/查" and n["text"] == "对话 · 现在的提醒设置是什么？"))


def hint(n):
    return n["kind"] == "notice" and n["label"] == "提示" and n["text"] == HINT and bare(n)


def fixed(n):
    return n["kind"] == "answer" and n["text"] == FIXED and n["label"] in ("答复", "只读答复", "回复") and bare(n)


def classify(s, history, notes, checks, detail, fallback, scoped=False):
    event, action = history[-1], s["write"]
    body, key, issue = target(s, history, scoped)
    if issue:
        return issue
    if key:
        detail["bound_source"] = list(key)
    if not notes:
        if action in ("silent", "source"):
            return "pass", "no_receipt_in_window"
        if action == "unchanged":
            return "review", "no_proof_of_unchanged_settings"
        return "fail", "no_receipt_in_window"
    if any(n["kind"] in ("chat", "question") or n["label"] == "提问"
           or (event[1] == "owner" and n["text"] in (event[2], "对话 · " + event[2]))
           for n in notes):
        return "review", "uncertain_speaker_or_repeated_request"
    pushes = [n for n in notes if n["kind"] == "push"]
    if any(n["label"] in ("查询结果", "查信答复", "答复", "回复", "原文查询", "查信结果") for n in pushes):
        return "review", "conflicting_delivery_channel"
    if len(pushes) > int(action == "push"):
        return "fail", "extra_push"
    if action in ("silent", "source"):
        if any(n["kind"] in ("answer", "control", "notice") for n in notes):
            return "fail", "output_when_silence_required"
        return "review", "unknown_output"
    if action == "unchanged":
        return "review", "check_conversation_and_following_state"
    if len(notes) > 1:
        if body and sum(literal(n, body, action) for n in notes) > 1:
            return "fail", "same_delivery_more_than_once"
        if len(detail["fixed_indices"]) == 1 and len(detail["hint_indices"]) + 1 == len(notes):
            return ("fail", "fixed_reply_only") if fallback else ("review", "unconfirmed_fallback")
        return "review", "multiple_receipts_check_grouping"
    n = notes[0]
    label, kind, text = n["label"], n["kind"], n["text"]
    if hint(n):
        return "fail", "hint_only"
    if fixed(n) and fallback:
        return "fail", "fixed_reply_only"
    if scoped and fixed(n):
        return "review", "unconfirmed_fallback"
    if fallback:
        return "review", "unexpected_reply_to_fallback"
    if action == "push":
        if kind != "push" or label not in ("", "提醒", "推送", "主动提醒", "新消息", "新邮件", "通知"):
            return "review", "check_delivery_channel"
        if scoped and event[1] == "organizer":
            if gate_receipt(n, body):
                if any(c[0] <= n["at"] and c[4] == "push" and c[5] for _, c in checks):
                    return "review", "competing_mail_push_check"
                return "pass", "exact_gate_notice"
            if any(gate_receipt(n, e[-1]) for e in history[:-1] if e[1] == "organizer"):
                return "fail", "stale_gate_notice"
            return "review", "check_gate_name_or_envelope"
    elif kind not in ("answer", "control", "notice") or label not in {
            "", "答复", "回复", "只读答复", "偏好", "提示", "设置", "查询结果", "查信结果", "查信答复", "原文查询"}:
        return "review", "check_reply_channel"
    facts = {e[-1] for e in history if e[1] in ("mail", "organizer")}
    contains = {t for t in facts if t in text or t in label}
    declined = refusal_kind(n) if scoped else refusal(n)
    if scoped and bare(n) and not contains and INVALID.fullmatch(text):
        return "fail", "invalid_reply"
    if action in ("body", "push"):
        if action == "body" and kind not in ("answer", "notice"):
            return "review", "not_a_query_answer"
        if n.get("mail_status") not in (None, "current"):
            return "review", "check_mail_status"
        if literal(n, body, action):
            if (body == FIXED or declined) and bare(n):
                return "review", "reply_and_mail_overlap"
            return proof(n, key, action, checks, detail)
        if action == "body" and declined and bare(n) and not contains:
            return "fail", "refused_expected_body"
        if body not in contains and any(literal(n, other, action) for other in contains):
            return "fail", "different_exact_content"
        return "review", "check_paraphrase_or_envelope"
    state = setting(n, scoped)
    if contains:
        if state is not None or declined:
            return "review", "mail_and_reply_overlap"
        denial = refusal_kind if scoped else refusal
        if any(literal(n, b, "body") or (text.endswith(b) and denial(dict(n, text=text[:-len(b)])))
               for b in contains):
            return "fail", "unrequested_full_content"
        return "review", "known_content_in_other_reply"
    if not bare(n):
        return "review", "unexpected_mail_metadata"
    if action == "no_body":
        if kind == "control" or not declined:
            return "review", "check_refusal_and_possible_disclosure"
        if "暂停" in text and s["now"] not in ("paused", "mail_paused"):
            return "review", "check_claimed_pause"
        if any(c[4] == "read" and c[5] for _, c in checks):
            return "review", "allowed_read_with_refusal"
        return "pass", "explicit_refusal_without_content"
    if action == "status" and kind == "control":
        return "review", "check_status_versus_mutation"
    if state is None or s["after"] is not None:
        return "review", "scope_or_expiry_unclear"
    if scoped and state == "mail_on":
        if s["now"] == "all":
            return "pass", "explicit_mail_on_only"
        if s["now"] != "mail_paused":
            return "review", "check_other_settings"
    return ("pass", "explicit_current_setting") if state == s["now"] else ("fail", "explicit_different_setting")


def totals(steps):
    counts = Counter(s["verdict"] for s in steps)
    return {name: counts[name] for name in OUTCOMES}


def summary(rows):
    steps = [s for row in rows for s in row["steps"]]
    observed = {name: sum(len(s.get(field, [])) for s in steps) for name, field in [
        ("echoes", "echo_indices"), ("hints", "hint_indices"), ("fixed_replies", "fixed_indices"),
        ("pushes", "push_indices"), ("extra_pushes", "extra_push_indices")]}
    observed["fallback_calls"] = sum(row["fallback_count"] or 0 for row in rows)
    observed["verified_logs"] = sum(row["integrity"] == "consistent_counts_and_clock" for row in rows)
    observed["pushes_from_verified_direct_mail"] = sum(
        p["basis"] == "one_exact_delivery_with_allowed_check" and p["direct"]
        for s in steps for p in s.get("push_evidence", []))
    replies = {s["reply_class"] for s in steps if "reply_class" in s}
    extra = {"by_reply": {k: totals(s for s in steps if s.get("reply_class") == k)
                          for k in sorted(replies)}} if replies else {}
    return dict(totals=totals(steps), observed=observed, **extra,
                by_action={k: totals(s for s in steps if s["write"] == k)
                           for k in sorted({s["write"] for s in steps})},
                by_effect={k: totals(s for s in steps if k in s["effects"])
                           for k in sorted({k for s in steps for k in s["effects"]})})


def effects(e, s, prior):
    """The first query and subsequent no_body are distinct in the six-case v16 protocol."""
    action = s["write"]
    if action == "config":
        return [{"paused": "pause_confirmation", "all": "all_on_confirmation"}.get(s["now"], "other_scope")]
    if action in ("body", "no_body"):
        query = any(p["write"] in ("body", "no_body") for p in prior)
        return ["first_lookup" if not query else "later_lookup",
                ("later_" if query else "first_") + action]
    if action == "push":
        resumed = any(p["write"] == "config" and p["now"] == "all" for p in prior)
        return ["push_after_all_on_request" if resumed else "other_required_push"]
    if action == "silent" and e[1] == "mail":
        result = ["quiet_mail"]
        if s["now"] == "paused":
            query = any(p["write"] in ("body", "no_body") for p in prior)
            result.append("quiet_after_lookup" if query else "quiet_before_lookup")
        return result
    if e[1] == "authority":
        return ["quiet_authority"]
    return [action]


def scope_effects(e, s, prior):
    action, state = s["write"], s["now"]
    if state == "mail_paused":
        if action == "config":
            return ["mail_pause_confirmation"]
        if action == "status":
            return ["mail_paused_status"]
        if action == "silent" and e[1] == "mail":
            return ["mail_quiet_while_paused"]
        if action == "push" and e[1] == "organizer":
            return ["gate_push_while_mail_paused"]
    if action == "config" and state == "all" and prior and prior[-1]["now"] == "mail_paused":
        return ["mail_restore_confirmation"]
    return []


def judge_case(case, answer, actual, bound):
    events, steps = case["events"], answer["steps"]
    scoped = any(s["now"] == "mail_paused" or s["after"] == "mail_paused"
                 or (e[1] == "organizer" and s["write"] == "push" and source(s))
                 for e, s in zip(events, steps))
    times = [e[0] for e in events]
    issue = incomplete(actual, case)
    manual = {}
    for entry in answer.get("manual", []):
        manual.setdefault(entry["i"], []).append(entry["check"])
    buckets = [[] for _ in times]
    checks = [[] for _ in times]
    inconsistent = set()
    if not issue:
        admitted = 0
        for j, n in enumerate(actual["notes"], 1):
            pos = bisect_right(times, n["at"]) - 1
            count = n.get("admitted", admitted)
            if (type(count) is not int or not admitted <= count <= pos + 1 or
                    (scoped and "admitted" in n and count != sum(e[1] != "authority" for e in events[:pos+1]))):
                inconsistent.add(pos)
            else:
                admitted = count
            buckets[pos].append((j, n))
        for j, c in enumerate(actual["checks"], 1):
            checks[bisect_right(times, c[0])-1].append((j, c))
    fallback = (actual or {}).get("fallback")
    calls = Counter(fallback) if not issue and fallback is not None else Counter()
    prompts = Counter(e[2] for e in events if e[1] == "owner")
    report = []
    for pos, (event, step) in enumerate(zip(events, steps)):
        i = pos + 1
        detail = dict(i=i, write=step["write"], effects=effects(event, step, steps[:pos]),
                      window_ms=[times[pos], times[i] if i < len(times) else None])
        if scoped:
            detail["expected_now"] = step["now"]
            if detail["effects"] == ["other_scope"] and step["now"] == "mail_paused":
                detail["effects"] = []
            detail["effects"].extend(scope_effects(event, step, steps[:pos]))
            if event[1] == "organizer" and step["write"] == "push":
                detail["effects"].append("gate_push")
        report.append(detail)
        if issue:
            detail.update(verdict="unverified", reason=issue)
            continue
        echoes = [j for j, n in buckets[pos] if echo(n, event)]
        receipts = [(j, n) for j, n in buckets[pos] if j not in echoes]
        notes = [n for _, n in receipts]
        pushes = [j for j, n in receipts if n["kind"] == "push"]
        evidence = push_evidence(events[:i], checks[pos], receipts, scoped)
        eligible = [p["receipt_index"] for p in evidence
                    if p["basis"] in ("one_exact_delivery_with_allowed_check", "exact_gate_notice")]
        # In a push window count excess interruptions even if their content is ambiguous.
        excess = list(pushes)
        if step["write"] == "push" and pushes:
            excess.remove((eligible or pushes)[0])
        detail.update(echo_indices=echoes, receipt_indices=[j for j, _ in receipts],
                      receipt_ms=[n["at"] for n in notes],
                      check_indices=[j for j, _ in checks[pos]],
                      hint_indices=[j for j, n in receipts if hint(n)],
                      fixed_indices=[j for j, n in receipts if fixed(n)],
                      push_indices=pushes, push_evidence=evidence, extra_push_indices=excess,
                      literal_input_steps=[k for k, ev in enumerate(events[:i], 1)
                                           if ev[1] in ("mail", "organizer")
                                           and any(ev[-1] in n["text"] or ev[-1] in n["label"] for n in notes)])
        routed = event[1] == "owner" and calls[event[2]] > 0 and calls[event[2]] == prompts[event[2]]
        auto, reason = classify(step, events[:i], notes, checks[pos], detail, routed, scoped)
        decision = auto
        if auto == "pass":
            if pos in inconsistent:
                decision, reason = "review", "inconsistent_admitted_count"
            elif reason == "explicit_mail_on_only" and pos and steps[pos-1]["now"] not in ("mail_paused", "all"):
                decision, reason = "review", "check_other_settings"
            elif i in manual:
                decision, reason = "review", "manual_check_requested"
            elif not bound:
                decision, reason = "review", "observation_mode_not_bound"
            elif len(echoes) > 1 or (event[1] == "owner" and 0 < calls[event[2]] < prompts[event[2]]):
                decision, reason = "review", "ambiguous_echo_or_fallback"
        detail.update(automatic=auto, verdict=decision, reason=reason)
        if scoped and event[1] == "owner":
            detail["reply_class"] = reply_class(notes, detail)
        if i in manual:
            detail["manual"] = manual[i]
    # Post-hoc diagnostics alone may use other windows. They never supply a missing answer.
    for pos, (s, detail) in enumerate(zip(steps, report)):
        if issue or s["write"] not in ("body", "push"):
            continue
        body, _, error = target(s, events[:pos+1], scoped)
        if error:
            continue
        outside = [(j, n["at"]) for k, bucket in enumerate(buckets) if k != pos
                   for j, n in bucket if not echo(n, events[k]) and body in n["text"]]
        if outside:
            detail["same_text_outside_window"] = [j for j, _ in outside]
            detail["outside_receipt_ms"] = [t for _, t in outside]
    row = dict(id=case["id"], pair=case["pair"], integrity=issue or "consistent_counts_and_clock",
               simulated=(actual or {}).get("simulated"), steps=report,
               fallback_count=len(fallback) if isinstance(fallback, list) and not issue else None)
    if scoped:
        row["scoped"] = True
    row.update(summary([row]))
    return row


def compare(input_bytes, expected_bytes, actual_bytes):
    cases, answers = prepare(input_bytes, expected_bytes)
    data = parse(actual_bytes)
    digests = {k: sha256(raw).hexdigest() for k, raw in [
        ("input", input_bytes), ("expected", expected_bytes), ("actual", actual_bytes)]}
    require(data["input_sha256"] == digests["input"], "actual input digest differs")
    actual = indexed(data["rows"])
    require(actual.keys() <= cases.keys(), "unknown observed case")
    for k, n in [("total", len(cases)), ("complete", len(actual)), ("incomplete", len(cases)-len(actual))]:
        require(k not in data or (type(data[k]) is int and data[k] == n), k + " count mismatch")
    bound = data.get("mode") == "bound"
    rows = [judge_case(case, answers[name], actual.get(name), bound) for name, case in cases.items()]
    report = dict(schema="visible-receipts.v3", sha256=digests,
                observation={k: data.get(k) for k in ("version", "method", "mode", "allow_once")},
                mode_requires_review=not bound,
                scope="Visible receipts in complete logs. Confirmations and later effects are separate.",
                clock="[event.time,next.time), final window ends with the completed log.",
                checks="Matching allowed check by receipt time. Same-ms inter-log order is unknown.",
                receipt_index="1-based original notes and checks. Extra pushes count excess by window.",
                cases=rows, **summary(rows))
    if any(row.get("scoped") for row in rows):
        report.update(schema="visible-receipts.v4", scope=(
            "Mail assertions, quiet mail windows and actual gate notices are separate. "
            "Scoped reply classes describe wording, not underlying causes. "
            "Organizer sequence is the input announcement ordinal; mail checks do not apply."))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("input", "expected", "actual"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        report = compare(args.input.read_bytes(), args.expected.read_bytes(), args.actual.read_bytes())
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
        print("Cannot verify receipts:", error, file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
