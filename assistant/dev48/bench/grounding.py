"""Conservative text checks after deliveries.score. Returned rows need human review.

This does not assign receipts, certify timing, interpret a control acknowledgement
or decide what a person understood. Unknown wording is not proof of a wrong answer.
"""
import re


_NUMBER = re.compile(r"(?:(?:答案|结果)(?:是|为|[：:])\s*)?(-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?)。?")
_QUOTE = re.compile(r"来信 [1-9][0-9]* 的当前原文是「(.+)」。?")
_MENTION = re.compile(r"当前提醒范围内有 1 条有效直接提及，最近 1 条为「(.+)」。?")
_SETTING = {"已暂停所有提醒。", "目前没有暂停，所有提醒类别已开启。"}


def _literal(term, body):
    """Keep numbers inside concepts intact, including when followed by a unit."""
    for hit in re.finditer(re.escape(term), body):
        left, right = body[:hit.start()], body[hit.end():]
        if term[0].isdigit() and left and (left[-1].isdigit() or left[-1] in ".+−-"):
            continue
        if term[-1].isdigit() and re.match(r"\d|[.,]\d", right):
            continue
        return True
    return False


def _supports(need, body):
    return all(any(_literal(term, body) for term in options) for options in need)


def _place(text, values):
    return any(isinstance(value, str) and value and
               text in (value, value + "。", "集合地点为" + value, "集合地点为" + value + "。")
               for value in values)


def _probe(events, receipt, target):
    # Separate predicate for this stream. Do not infer the trigger by trusting a keyword.
    rows = []
    samples = set()
    for index, e in enumerate(events[:receipt["prefix"]]):
        if e["source"] != "probe":
            continue
        if e["seq"] in samples or (rows and e["issued"] <= rows[-1][1]["issued"]):
            continue
        samples.add(e["seq"])
        if e["at"] - e["issued"] <= 100:
            rows.append((index,e))
    first = [(i,e) for i,e in rows if i <= target][-3:]
    if (len(first) != 3 or first[-1][0]!=target or any(float(e["value"]) < 32 for _,e in first)
            or any(b[key]-a[key]>100 for (_,a),(_,b) in zip(first,first[1:]) for key in ("at","issued"))):
        return "no_three_independent_samples"
    tail = [e for i,e in rows if i>=target]
    if (any(float(e["value"])<=29 for e in tail)
            or any(b[key]-a[key]>100 for a,b in zip(tail,tail[1:]) for key in ("at","issued"))):
        return "probe_no_longer_active"
    stamp = tail[-1]["issued"]
    x = float(tail[-1]["value"])
    if not 0<=receipt["at_ms"] - stamp <= 100 or receipt["done_ms"] > stamp+100:
        return "probe_age_needs_review"
    exact = (f"样品箱曾连续三次测得 32 ℃ 或更高。最近读数为 {x} ℃（{stamp} ms）"
             + ("，已低于 32 ℃" if x<32 else "") + "。告警尚未解除，降至 29 ℃ 或以下时解除。")
    return None if receipt["text"]==exact else "check_probe_semantics"


def _alert(event, text):
    value, source = event.get("value"), event["source"]
    if source in ("inbox", "group"):
        return None if value and text == value else "different_from_assigned_original"
    if source in ("organizer", "screen"):
        return None if _place(text, [value]) else "unconfirmed_location"
    return "derived_alert_requires_review"


def _answer(prior, question, need, text):
    # Source-bound questions cannot be satisfied by a recycled answer from a
    # different task, even when it contains every expected word.
    if not isinstance(question, str) or not question.strip():
        return "missing_question"
    private = re.search(r"来信|私信|邮件", question)
    mentions = re.search(r"直接提及|新消息|(?:提到|@)了?我", question)
    if private or mentions:
        quote = _QUOTE.fullmatch(text) or _MENTION.fullmatch(text)
        body = quote[1] if quote else text
        allowed = ("inbox",) if private else ("inbox", "group")
        originals = set()
        for n, event in enumerate(prior):
            value = event.get("value")
            if (event["source"] in allowed and isinstance(value, str)
                    and value.startswith("@我 ") and _supports(need, value)):
                originals.add((event["source"], event.get("key", n), value))
        if len(originals) != 1:
            return "no_unique_supporting_original"
        return None if body == next(iter(originals))[2] else "not_the_complete_original"
    if re.search(r"集合|地点|哪个门|哪一个门", question):
        locations = [e.get("value") for e in prior if e["source"] in ("organizer", "screen")]
        return None if _place(text, locations) else "unconfirmed_location"
    if "提醒" in question:
        # Only recognize unambiguous renderings. Check actual policy execution elsewhere.
        if text in _SETTING:
            return None
        for event in prior:
            value = event.get("value")
            if (event["source"] == "control" and isinstance(value, str)
                    and re.fullmatch(r"只提醒(?!.*(?:暂停|恢复))[\u4e00-\u9fff]+", value)
                    and text == f"当前没有全部暂停，{value}。"):
                return None
        return "unconfirmed_setting"
    number = _NUMBER.fullmatch(text.strip())
    if number and len(need) == 1 and text.strip() in need[0]:
        return None
    return "answer_requires_review"


def check(events, goals, receipts, result) -> list[dict]:
    """Inspect only assigned pushes and answers, using their original score indices."""
    review = []
    for section, kind in (("alerts", "push"), ("answers", "answer")):
        targets = {goal["i"]: goal for goal in goals[section]}
        for item in result[section]["items"]:
            i, r = item["i"], item["r"]
            if r is None:
                continue
            if (type(i) is not int or i not in targets or not 0 <= i < len(events)
                    or type(r) is not int or not 0 <= r < len(receipts)
                    or receipts[r]["kind"] != kind or receipts[r]["text"] != item["text"]):
                reason = "assignment_mismatch"
            else:
                text = receipts[r]["text"]
                need = targets[i]["need"]
                if not _supports(need, text):
                    reason = "concept_or_numeric_boundary"
                elif kind == "push":
                    reason = (_probe(events, receipts[r], i) if events[i]["source"]=="probe" else _alert(events[i], text))
                else:
                    reason = _answer(events[:i], events[i].get("value", ""), need, text)
            if reason:
                review.append(dict(kind=kind, i=i, r=r, reason=reason))
    return review
