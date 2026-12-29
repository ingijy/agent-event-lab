"""Check paired counterexamples with one pending draft and one intervening update.

This is an offline thought experiment on structured inputs. The example
policies never receive case IDs, reference actions, or the other branch.
"""

import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ACTIONS = {"send", "suppress", "replace"}


def decide(draft, update, *, check_revision):
    """Apply one already interpreted update. No text or audio parsing."""
    kind = update["kind"]
    same = draft["item"] == update["item"]
    if kind == "allow_only":
        return "send" if same else "suppress"
    if not same:
        return "send"
    if kind == "ack":
        return "suppress" if not check_revision or update["rev"] == draft["rev"] else "send"
    if kind not in ("edit", "settled"):
        raise ValueError(f"unknown update kind {kind}")
    if check_revision and update["rev"] <= draft["rev"]:
        return "send"
    if kind == "settled":
        return "suppress"
    return "send" if draft["text"] == update["text"] else "replace"


def inspect(pairs, reference):
    """Score by branch and compute the ceiling for a fixed pre-update action."""
    seen, rows, ceiling = set(), [], 0
    for pair in pairs:
        draft, branches = pair["draft"], pair["branches"]
        if len(branches) != 2:
            raise ValueError("each pair must have two branches")
        labels = []
        for branch in branches:
            key, event = branch["id"], branch["update"]
            if key in seen:
                raise ValueError(f"duplicate case {key}")
            seen.add(key)
            predictions = (
                "send",
                "suppress",
                decide(draft, event, check_revision=False),
                decide(draft, event, check_revision=True),
            )
            expected = reference[key]["action"]
            if expected not in ACTIONS:
                raise ValueError(f"invalid reference for {key}")
            labels.append(expected)
            rows.append((key, expected, predictions))
        # Any action fixed before the split must be identical on both paths.
        ceiling += max(Counter(labels).values())
    if not pairs or seen != set(reference):
        raise ValueError("cases and references must match and be nonempty")
    return sorted(rows), ceiling


def score_boundary(case, reference):
    """Deliberately test the single-source assumption against a different source."""
    draft, event = case["draft"], case["update"]
    return (
        decide(draft, event, check_revision=False),
        decide(draft, event, check_revision=True),
        reference[case["id"]]["action"],
    )


def main():
    pairs = json.loads((ROOT / "pairs.json").read_text(encoding="utf-8"))
    reference = json.loads((ROOT / "reference.json").read_text(encoding="utf-8"))
    case = json.loads((ROOT / "boundary.json").read_text(encoding="utf-8"))
    arrival, revision, expected = score_boundary(case, reference)
    reference.pop(case["id"])
    rows, ceiling = inspect(pairs, reference)
    print(f"Best fixed action per pair before the update: {ceiling}/{len(rows)}")
    for index, name in enumerate(("always send", "always suppress", "arrival order", "revision check")):
        errors = [k for k, expected, pred in rows if pred[index] != expected]
        print(f"{name:16} {len(rows) - len(errors)}/{len(rows)}  mismatches: {', '.join(errors) or '-'}")
    print(f"Separate cross-source case {case['id']}: arrival={arrival}, "
          f"revision={revision}, expected={expected}")


if __name__ == "__main__":
    main()
