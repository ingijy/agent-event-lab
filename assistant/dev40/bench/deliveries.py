"""Local engineering diagnostics. Literal evidence cannot establish semantic correctness.

Indices i and r always refer to the full original events and receipts lists.
Deadlines include the last millisecond; invalidation takes effect at 'until'.
Malformed evidence raises ValueError rather than producing a partial score.
"""
import math
import re


_KINDS = {"push", "answer", "preview", "control", "failure", "invalid"}
_NEGATION = re.compile(r"(?:不是|并非|不再是|不在|没有|并未|尚未|未曾|不再|并不|未|不|非)\s*$")


def _require(ok, path):
    if not ok:
        raise ValueError("Invalid or incomplete evidence at " + path)


def _number(x):
    return type(x) in (float, int) and 0 <= x < math.inf


def _terms(x):
    return isinstance(x, list) and all(isinstance(s, str) and s.strip() for s in x)


def _validate(events, goals, receipts):
    _require(isinstance(events, list), "events")
    _require(isinstance(goals, dict), "goals")
    _require(isinstance(receipts, list), "receipts")
    for i, event in enumerate(events):
        _require(isinstance(event, dict) and _number(event.get("at"))
                 and (not i or events[i-1]["at"] <= event["at"]), f"events[{i}].at")
        _require(isinstance(event.get("source"), str) and event["source"].strip(), f"events[{i}].source")
    chats = {i for i, e in enumerate(events) if e["source"] == "chat"}
    for section in ("alerts", "answers"):
        _require(isinstance(goals.get(section), list), "goals." + section)
        seen = set()
        for j, goal in enumerate(goals[section]):
            path = f"goals.{section}[{j}]"
            _require(isinstance(goal, dict), path)
            i = goal.get("i")
            _require(type(i) is int and 0 <= i < len(events) and i not in seen
                     and ((i in chats) == (section == "answers")), path + ".i")
            seen.add(i)
            _require(isinstance(goal.get("need"), list) and goal["need"]
                     and all(_terms(group) and group for group in goal["need"]), path + ".need")
            if section == "answers":
                _require(_terms(goal.get("forbid")), path + ".forbid")
                _require(goal.get("until") is None, path + ".until (only alerts expire)")
            else:
                _require(_terms(goal.get("forbid", [])), path + ".forbid")
                _require("until" in goal and (goal["until"] is None or
                         (_number(goal["until"]) and goal["until"] >= events[i]["at"])), path + ".until")
        if section == "answers":
            _require(seen == chats, "goals.answers (one entry per chat)")
    for r, row in enumerate(receipts):
        _require(isinstance(row, dict) and isinstance(row.get("kind"), str)
                 and row["kind"] in _KINDS, f"receipts[{r}].kind")
        _require(isinstance(row.get("text"), str), f"receipts[{r}].text")
        _require(_number(row.get("done_ms")) and (not r or receipts[r-1]["done_ms"] <= row["done_ms"]),
                 f"receipts[{r}].done_ms")


def _assignment(weights):
    """Rectangular Hungarian assignment. Zero-weight edges stand for unmatched rows."""
    n = len(weights)
    m = max(n, len(weights[0]) if n else 0)
    u, v, owner = [0] * (n + 1), [0] * (m + 1), [0] * (m + 1)
    for i, row in enumerate(weights, 1):
        owner[0], col = i, 0
        slack, prev, used = [math.inf] * (m + 1), [0] * (m + 1), set()
        while owner[col]:
            used.add(col)
            source = owner[col]
            delta = math.inf
            for j in range(1, m + 1):
                if j in used:
                    continue
                weight = weights[source-1][j-1] if j <= len(row) else 0
                cost = -weight - u[source] - v[j]
                if cost < slack[j]:
                    slack[j], prev[j] = cost, col
                if slack[j] < delta:
                    delta, target = slack[j], j
            for j in range(m + 1):
                if j in used:
                    u[owner[j]] += delta
                    v[j] -= delta
                else:
                    slack[j] -= delta
            col = target
        while col:
            owner[col] = owner[prev[col]]
            col = prev[col]
    return {i-1: j-1 for j, i in enumerate(owner) if i and j and j <= len(weights[i-1])
            and weights[i-1][j-1] > 0}


def _evidence(goal, text):
    """All concepts must occur. A negated old value still needs human interpretation."""
    hits = [[t for t in group if t in text] for group in goal["need"]]
    if not all(hits):
        return None, None
    forbidden = [t for t in goal.get("forbid", []) if t in text]
    if forbidden:
        return None, {"reason": "forbidden_text", "terms": forbidden}
    # Do not count a bare positive term when all its occurrences are explicitly
    # negated. An independently required negative concept can supply that polarity.
    literal = {t for group in hits for t in group}

    def affirmative(term):
        for match in re.finditer(re.escape(term), text):
            neg = _NEGATION.search(text[:match.start()])
            if not neg or neg[0].strip() in literal:
                return True
        return False

    selected = [next((t for t in group if affirmative(t)), None) for group in hits]
    if not all(selected):
        return None, {"reason": "possibly_negated", "terms": [g for g, t in zip(hits, selected) if not t]}
    return selected, None


def _section(events, goals, receipts, kind, limit, issues, review):
    goals = sorted(goals, key=lambda g: g["i"])
    rows = [(r, row) for r, row in enumerate(receipts) if row["kind"] == kind]
    n, m = len(goals), len(rows)
    # A single timely match dominates every combination of late/expired ones.
    # Among equal counts, prefer earlier writes. No receipt is consumed twice.
    base, scale = min(n, m) + 1, n * m + 1
    priority = {"timely": base**2, "late": base, "expired": 1}
    weights = [[0] * m for _ in goals]
    edges, choices = {}, [[] for _ in rows]
    for g, goal in enumerate(goals):
        i, until = goal["i"], goal.get("until")
        at = events[i]["at"]
        for j, (r, row) in enumerate(rows):
            done = row["done_ms"]
            if done < at:
                continue
            terms, rejected = _evidence(goal, row["text"])
            if rejected:
                review.append(dict(kind=kind, i=i, r=r, **rejected))
            if terms is None:
                continue
            if until is not None and done >= until:
                status = "expired"
            else:
                status = "timely" if done <= at + limit else "late"
            edges[g, j] = (status, terms)
            choices[j].append(i)
            weights[g][j] = priority[status] * scale + m - j

    assigned = _assignment(weights)
    used = set(assigned.values())
    items, extras = [], []
    counts = dict(timely=0, late=0, expired=0, missing=0)
    for g, goal in enumerate(goals):
        i, j = goal["i"], assigned.get(g)
        at = events[i]["at"]
        item = dict(i=i, at=at, deadline_ms=at+limit, until=goal.get("until"), r=None,
                    done_ms=None, delay_ms=None, text=None, status="missing", terms=[])
        if j is not None:
            r, row = rows[j]
            status, terms = edges[g, j]
            item.update(r=r, done_ms=row["done_ms"], delay_ms=row["done_ms"]-at,
                        text=row["text"], status=status, terms=terms)
        counts[item["status"]] += 1
        if item["status"] != "timely":
            issues.append(dict(kind=kind, i=i, r=item["r"], reason=item["status"]))
        items.append(item)
    for j, (r, row) in enumerate(rows):
        if len(choices[j]) > 1:
            review.append(dict(kind=kind, r=r, candidates=choices[j], reason="overlapping_goals"))
        if j not in used:
            extras.append(dict(r=r, text=row["text"], done_ms=row["done_ms"], candidates=choices[j]))
            issues.append(dict(kind=kind, r=r, reason="extra"))
    if extras or (kind == "answer" and counts["missing"]):
        review.append(dict(kind=kind, reason="unmatched_text_or_missing",
                           missing=[x["i"] for x in items if x["status"] == "missing"],
                           extras=[x["r"] for x in extras]))
    result = dict(expected=n, received=m, **counts, extra=len(extras), items=items, extras=extras)
    if kind == "answer":
        result["no_useful"] = counts["missing"]
    return result


def score(events, goals, receipts):
    """Count written pushes and useful answers, with separate diagnostic evidence.

    Missing/extra answers are unmatched by the literal checks. A single wrong
    answer can account for both; review before claiming a physical omission.
    Preview, control, invalid and failure lines never fulfill an alert or answer.
    """
    _validate(events, goals, receipts)
    issues, review, other = [], [], []
    alerts = _section(events, goals["alerts"], receipts, "push", 1500, issues, review)
    answers = _section(events, goals["answers"], receipts, "answer", 1000, issues, review)
    for r, row in enumerate(receipts):
        if row["kind"] not in ("push", "answer"):
            other.append(dict(r=r, kind=row["kind"], done_ms=row["done_ms"], text=row["text"]))
            if row["kind"] in ("failure", "invalid"):
                issues.append(dict(kind=row["kind"], r=r, reason="execution"))
    return dict(alerts=alerts, answers=answers, issues=issues, review=review, other=other)
