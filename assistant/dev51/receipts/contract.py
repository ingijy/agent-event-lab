"""Ideal proactive receipts for one recipient, with no intervening queries.

Human keys supply the action facts independently of all three permissions.
Every required receipt succeeds. Silent changes never update the recipient's
last actionable body. The first body is already received by assumption.

Extra convention for revisions with push but no invalidate permission:
deliver the current body without referring to or correcting the old number.
The latest received instruction is then the basis for subsequent decisions.
"""


def _notice(kind, ref_step=None, text=None):
    return {"kind": kind, "ref_step": ref_step, "text": text}


def _receipts(steps, facts):
    if not steps or facts[:1] != ["live"]:
        raise ValueError("Each history starts with a received live instruction")

    ref = None
    known = None
    for i, (step, fact) in enumerate(zip(steps, facts, strict=True), 1):
        # read governs replies only. A missing fact grants no reason to retire.
        if fact == "unknown":
            yield _notice("silent")
            continue
        if fact == "stop":
            if ref is not None and step["invalidate"]:
                yield _notice("retire", ref)
                ref = known = None
            else:
                yield _notice("silent")
            continue
        if fact not in ("live", "revised"):
            raise ValueError(f"Unknown action label at step {i}")

        # live always means the original instruction, even after a reversion.
        # The keys assign no finer identities to revisions, so use their text.
        current = (fact, step["text"] if fact == "revised" else None)
        if current == known:
            yield _notice("silent")
        elif i == 1 or step["push"]:
            yield _notice("body", ref if step["invalidate"] else None, step["text"])
            ref, known = i, current
        elif ref is not None and step["invalidate"]:
            # Only the old number is unsafe. Do not claim the work stopped.
            yield _notice("check", ref)
            ref = known = None
        else:
            yield _notice("silent")


def expected(stories: list[dict], keys: dict[str, list[str]]) -> dict[str, list[dict]]:
    """Return one notice per step. ref_step is a 1-based body step or None."""
    result = {}
    for story in stories:
        sid = story["id"]
        if sid in result:
            raise ValueError(f"Duplicate history {sid!r}")
        result[sid] = list(_receipts(story["steps"], keys[sid]))
    if result.keys() != keys.keys():
        raise ValueError("Stories and human keys must identify the same histories")
    return result


def self_test():
    """Contrast a silent reversion with a corrected one, then vary push."""
    original = dict(assignee="me", state="active", text="A",
                    read=True, push=True, invalidate=True)
    changed = dict(original, text="B", read=False, push=False)
    closed = dict(original, state="done")
    for allowed in (False, True):
        steps = [original, dict(changed, invalidate=allowed), original, closed]
        got = expected([{"id": "x", "steps": steps}],
                       {"x": ["live", "revised", "live", "stop"]})["x"]
        want = [
            ("body", None, "A"),
            ("check", 1, None) if allowed else ("silent", None, None),
            ("body", None, "A") if allowed else ("silent", None, None),
            ("retire", 3 if allowed else 1, None),
        ]
        if [(r["kind"], r["ref_step"], r["text"]) for r in got] != want:
            raise AssertionError((allowed, got, want))
        # With push, correction permission determines only the reference.
        steps = [original, dict(changed, push=True, invalidate=allowed),
                 dict(original, text="C")]
        got = expected([{"id": "x", "steps": steps}],
                       {"x": ["live", "revised", "revised"]})["x"]
        if got[1:] != [_notice("body", 1 if allowed else None, "B"),
                       _notice("body", 2, "C")]:
            raise AssertionError((allowed, got))
    return True
