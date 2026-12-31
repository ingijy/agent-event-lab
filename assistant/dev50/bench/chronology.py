"""Review hints for public, single-dispatcher Console recordings.

Events are in admitted order. The clock starts at the same origin for each
admission and completed write. Ties use the count admitted at write completion.
All findings need review. An empty list says nothing about answer content,
per-event delivery, deadlines, or whether the recording is authentic.
"""

_SOURCES = {"group", "inbox", "probe", "screen", "organizer", "chat", "control"}
_KINDS = {"push", "answer", "preview", "control", "failure", "invalid"}
_PAUSE = "先别给我发任何提醒了"
_RESUME = "恢复全部提醒"


def _number(x):
    return type(x) in (int, float) and 0 <= x < float("inf")


def _shape(events, accepted_ns, receipts):
    if not isinstance(events, list) or not events:
        return [{"reason": "invalid_events"}]
    if not isinstance(accepted_ns, (tuple, list)) or len(accepted_ns) != len(events):
        return [{"reason": "incomplete_admissions"}]
    if not isinstance(receipts, list):
        return [{"reason": "invalid_receipts"}]
    review = []
    for i, (event, ns) in enumerate(zip(events, accepted_ns)):
        if (not isinstance(event, dict) or not _number(event.get("at"))
                or not isinstance(event.get("source"), str) or event["source"] not in _SOURCES):
            review.append(dict(reason="invalid_event", i=i))
        if type(ns) is not int or ns < 0:
            review.append(dict(reason="invalid_admission", i=i))
    for r, row in enumerate(receipts):
        if (not isinstance(row, dict) or not isinstance(row.get("kind"), str)
                or row["kind"] not in _KINDS or not isinstance(row.get("text"), str)
                or not row["text"].strip() or not _number(row.get("done_ms"))
                or type(row.get("done_ns")) is not int or row["done_ns"] < 0
                or type(row.get("prefix")) is not int or not 0 <= row["prefix"] <= len(events)):
            review.append(dict(reason="invalid_receipt", r=r))
    return review


def check(events, accepted_ns, receipts) -> list[dict]:
    """Return review entries indexed by original event i and/or receipt r.

    Malformed records stop interpretation. Otherwise advance through admitted
    events exactly once. Control echoes in this Console are synchronous.
    No message body is used to pair a question with an answer.
    """
    review = _shape(events, accepted_ns, receipts)
    if review:
        return review
    for i in range(1, len(events)):
        if events[i]["at"] < events[i - 1]["at"]:
            review.append(dict(reason="plan_out_of_order", i=i))
        if accepted_ns[i] < accepted_ns[i - 1]:
            review.append(dict(reason="admissions_out_of_order", i=i))

    controls = set()
    echoed = set()
    for i, event in enumerate(events):
        if event["source"] == "control":
            controls.add(i)
            if event.get("value") not in (_PAUSE, _RESUME):
                review.append(dict(reason="unknown_control", i=i))

    cursor = pending = 0
    has_signal = False
    paused_at = None
    for r, row in enumerate(receipts):
        p, done, kind = row["prefix"], row["done_ns"], row["kind"]
        # A printed millisecond value must represent the same nanosecond stamp.
        num, den = row["done_ms"].as_integer_ratio()
        if abs(num * 1_000_000 - done * den) * 2 > den:
            review.append(dict(reason="clock_units_disagree", r=r))
        if r and done < receipts[r - 1]["done_ns"]:
            review.append(dict(reason="writes_out_of_order", r=r))
        if p and done < accepted_ns[p - 1]:
            review.append(dict(reason="write_before_admission", i=p - 1, r=r))
        if p < len(events) and done > accepted_ns[p]:
            review.append(dict(reason="prefix_omits_admission", i=p, r=r))
        if p < cursor:
            review.append(dict(reason="prefix_decreased", r=r))
            continue
        while cursor < p:
            event = events[cursor]
            if event["source"] == "chat":
                pending += 1
            elif event["source"] == "control":
                if event.get("value") == _PAUSE:
                    paused_at = cursor
                elif event.get("value") == _RESUME:
                    paused_at = None
            else:
                has_signal = True
            cursor += 1

        if kind == "control":
            i = p - 1
            if i not in controls:
                review.append(dict(reason="control_without_current_input", r=r))
                continue
            if i in echoed:
                review.append(dict(reason="duplicate_control_feedback", i=i, r=r))
            echoed.add(i)
            command = events[i].get("value")
            if command in (_PAUSE, _RESUME) and row["text"] != "规则已生效 · " + command:
                review.append(dict(reason="unconfirmed_control", i=i, r=r))
        elif kind == "answer":
            if pending:
                pending -= 1
            else:
                review.append(dict(reason="answer_without_prior_question", r=r))
        elif kind in ("push", "preview"):
            if not has_signal:
                review.append(dict(reason="notice_without_prior_signal", r=r))
            if paused_at is not None:
                review.append(dict(reason="notice_during_pause", kind=kind, i=paused_at, r=r))

    for i in sorted(controls - echoed):
        review.append(dict(reason="missing_control_feedback", i=i))
    return review
